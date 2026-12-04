"""Score locked, independently labelled RT windows against a completed scientific record."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path


ENDPOINTS = {"paired_candidate", "single_polarity_lead", "ion_peak"}
BLANKS = {"blank", "substrate_blank", "reagent_blank"}


def validate_labels(document):
    if document.get("schema") != "candidate-window-labels-v1" or not document.get("study_id"):
        raise ValueError("invalid label schema or missing study_id")
    labels = document.get("labels")
    if not isinstance(labels, list) or not labels:
        raise ValueError("no labelled windows")
    identifiers, windows = set(), defaultdict(list)
    for label in labels:
        for field in ("label_id", "injection_id", "target_id", "reference"):
            if not isinstance(label.get(field), str) or not label[field].strip():
                raise ValueError(f"missing {field}")
        key = label["label_id"]
        if key in identifiers:
            raise ValueError(f"duplicate label_id: {key}")
        identifiers.add(key)
        if (label.get("endpoint") not in ENDPOINTS or label.get("expected") not in {"present", "absent", "unknown"}
                or label.get("context") not in {"reaction", "blank", "neighbor"}):
            raise ValueError(f"{key}: invalid endpoint, context or expected state")
        if label["context"] == "blank" and label["endpoint"] != "ion_peak":
            raise ValueError(f"{key}: blanks must use the ion_peak detector endpoint")
        channels, bounds = label.get("channels"), label.get("rt_window_min")
        needed = 2 if label["endpoint"] == "paired_candidate" else 1
        if (not isinstance(channels, dict) or set(channels) - {"+", "-"} or len(channels) != needed
                or any(not isinstance(v, str) or not v.strip() for v in channels.values())
                or len(set(channels.values())) != needed):
            raise ValueError(f"{key}: invalid channels")
        if (not isinstance(bounds, list) or len(bounds) != 2 or any(type(t) not in (float, int) or not math.isfinite(t)
                for t in bounds) or not 0 <= bounds[0] < bounds[1]):
            raise ValueError(f"{key}: invalid RT window")
        # Overlapping windows for the same physical endpoint could count one peak twice.
        scope = label["injection_id"], label["endpoint"], tuple(sorted(channels.items()))
        for lo, hi in windows[scope]:
            if max(lo, bounds[0]) <= min(hi, bounds[1]):
                raise ValueError(f"{key}: overlapping labelled windows for the same channels")
        windows[scope].append(bounds)
    return labels


def coverage_ok(records, lo, hi):
    covered = False
    for record in records:
        left, right = record.get("rt_min"), record.get("rt_max")
        if record["status"] == "acquired":
            covered |= left is not None and right is not None and left <= lo <= hi <= right
        elif left is None or right is None or max(lo, left) <= min(hi, right):
            return False
    return covered


def score_windows(science, document):
    labels = validate_labels(document)
    result = science.get("candidate_comparison") or {}
    if result.get("protocol") not in ("dual-polarity-candidates-v2", "dual-polarity-candidates-v3"):
        raise ValueError("a v2 or v3 candidate_comparison record is required")
    samples = {r["injection_id"]: r for r in science["samples"]}
    candidate_rows = {r["injection_id"]: r for r in result["samples"]}
    obs = {o["observation_id"]: o for o in science["observations"]}
    by_injection, coverage = defaultdict(list), defaultdict(list)
    for oid, o in obs.items():
        if o.get("detector") == "MS" and o.get("status") == "detected":
            by_injection[o["injection_id"]].append(oid)
    for c in science["coverage"]:
        if c.get("detector") == "MS":
            coverage[c["injection_id"], c.get("polarity"), c["channel_id"]].append(c)
    failed = {r["injection_id"] for r in science.get("failures", []) if not r.get("channel_id")}
    rows, total, strata = [], Counter(), defaultdict(Counter)
    for label in labels:
        inj, target, endpoint = label["injection_id"], label["target_id"], label["endpoint"]
        channels, expected, context = label["channels"], label["expected"], label["context"]
        lo, hi = label["rt_window_min"]
        row = {**label, "matched_observations": [], "ambiguous_observations": []}
        sample, candidate = samples.get(inj), candidate_rows.get(inj)
        valid_channels = {sign: coverage_ok(coverage[inj, sign, ch], lo, hi) for sign, ch in channels.items()}
        row["channel_window_covered"] = valid_channels
        group_type = "groups" if endpoint == "paired_candidate" else "single_polarity_groups"
        groups = [g for g in result.get(group_type, []) if target in g["candidate_target_ids"]]
        keys = {target}
        if candidate:
            keys.update(g["target_id"] for g in groups if g["reaction_id"] == candidate.get("reaction_id")
                        and g["method_id"] == candidate.get("method_id"))
        names = {"+": "positive", "-": "negative"}
        registered = candidate and any(
            all(ch in evidence.get(names[sign], {}).get("channel_ids", []) for sign, ch in channels.items())
            for key, evidence in candidate.get("sampling_evidence", {}).items()
            if key in keys and key in candidate["target_statuses"])
        if expected == "unknown":
            outcome = "truth_unknown"
        elif not sample or (sample.get("role") in BLANKS) != (context == "blank"):
            outcome = "sample_or_role_mismatch"
        elif not all(valid_channels.values()) or inj in failed:
            outcome = "insufficient_coverage"
        elif endpoint != "ion_peak" and (not registered or candidate.get("status") in
                {"read_failed", "not_reaction", "unverified_method"}):
            outcome = "target_not_evaluable"
        else:
            def within(oid):
                o = obs[oid]
                return (o["injection_id"] == inj and channels.get(o.get("polarity")) == o["channel_id"]
                        and lo <= o["rt_min"] <= hi)

            hits, ambiguous = [], set()
            if endpoint == "ion_peak":
                hits = [[oid] for oid in by_injection[inj] if within(oid)]
            else:
                for group in groups:
                    for m in group["members"]:
                        if m["injection_id"] != inj:
                            continue
                        if endpoint == "paired_candidate":
                            ids = [m["positive_observation_id"], m["negative_observation_id"]]
                            if any(channels.get(obs[oid].get("polarity")) != obs[oid]["channel_id"] for oid in ids):
                                continue
                            if all(within(oid) for oid in ids):
                                hits.append(ids)
                            elif any(within(oid) for oid in ids):
                                ambiguous.update(ids)
                        else:
                            oid = m["observation_id"]
                            state = m["counterpart_by_target"].get(target)
                            if within(oid) and state and state != "paired_candidate":
                                if state == "ambiguous_pair" or group["status"] == "ambiguous_match":
                                    ambiguous.add(oid)
                                else:
                                    hits.append([oid])
                ambiguous.update(oid for oid in candidate["ambiguous_observation_ids"] if within(oid))
            row["matched_observations"] = sorted(hits)
            row["ambiguous_observations"] = sorted(ambiguous)
            if ambiguous or len(hits) > 1:
                outcome = "ambiguous"
            elif expected == "present":
                outcome = "true_positive" if hits else "false_negative"
            else:
                outcome = "false_positive" if hits else "true_negative"
        row["outcome"] = outcome
        row["wrong_neighbor_assignment"] = context == "neighbor" and outcome == "false_positive"
        rows.append(row)
        total[outcome] += 1
        strata[endpoint, context][outcome] += 1
    return {"schema": "candidate-window-evaluation-v1", "study_id": document["study_id"],
            "protocol": result["protocol"], "counts": dict(sorted(total.items())),
            "wrong_neighbor_assignments": sum(r["wrong_neighbor_assignment"] for r in rows),
            "strata": [{"endpoint": k[0], "context": k[1], "counts": dict(sorted(v.items()))}
                       for k, v in sorted(strata.items())], "windows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scientific", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--labels-sha256", required=True, help="Label digest recorded before predictions were opened.")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        source, labels = args.scientific.read_bytes(), args.labels.read_bytes()
        digest = hashlib.sha256(labels).hexdigest()
        if digest != args.labels_sha256.lower():
            raise ValueError("label digest differs from the locked digest")
        score = score_windows(json.loads(source.decode("utf-8-sig")), json.loads(labels.decode("utf-8-sig")))
        score.update(labels_sha256=digest, scientific_sha256=hashlib.sha256(source).hexdigest())
        output = json.dumps(score, ensure_ascii=False, indent=2, allow_nan=False)
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(output + "\n")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()
