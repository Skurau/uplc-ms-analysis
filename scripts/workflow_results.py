"""Compare every scientific field and verify completion of the requested analysis."""

import json
from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile

from compare_runs import injection_rows, valid_digest


STAGES = ("samples", "channels", "peak_selection", "integration_boundaries", "areas",
          "normalization", "ranking_selection", "task_results")
IDENTIFIERS = ("sample_id", "injection_id", "method_id", "target_id", "group_id", "channel_id",
               "observation_id", "left_injection_id", "right_injection_id")
ABSENT = object()


def stage_for(path):
    key = path[-1] if path else ""
    top = path[0] if path else ""
    if top == "samples":
        return "samples"
    if top in ("inputs", "coverage", "failures"):
        return "channels"
    if top == "selection" or "ranking" in path or isinstance(key, str) and (
            key in ("rank", "leader", "leaders") or key.startswith("leader_")):
        return "ranking_selection"
    if "observations" in path:
        if any(isinstance(part, str) and part.startswith("area") for part in path):
            return "areas"
        if key in {"left_scan", "right_scan", "left_point_index", "right_point_index", "left_rt_min",
                   "right_rt_min", "left_baseline", "right_baseline"}:
            return "integration_boundaries"
        return "peak_selection"
    if "reference_observations" in path or isinstance(key, str) and key.endswith("_observation_id") and "normalizer" not in key:
        return "peak_selection"
    if isinstance(key, str):
        if "normaliz" in key or "response" in key or "fold" in key:
            return "normalization"
        if "area" in key:
            return "areas"
    return "task_results"


def compare_results(left_science, right_science):
    """Prefer the earliest changed processing stage, preserving list order and numeric types."""
    first = {}

    def visit(left, right, path, context):
        if isinstance(left, dict) or isinstance(right, dict):
            row = left if isinstance(left, dict) else right
            context = {**context, **{k: row[k] for k in IDENTIFIERS if k in row}}
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                visit(left.get(key, ABSENT), right.get(key, ABSENT), (*path, key), context)
            return
        if isinstance(left, list) and isinstance(right, list):
            for i, (a, b) in enumerate(zip(left, right)):
                visit(a, b, (*path, i), context)
            if len(left) != len(right):
                i = min(len(left), len(right))
                visit(left[i] if i < len(left) else ABSENT, right[i] if i < len(right) else ABSENT, (*path, i), context)
            return
        if type(left) is type(right) and left == right and (not isinstance(left, float) or left.hex() == right.hex()):
            return
        stage = stage_for(path)
        if stage not in first:
            location = "$" + "".join(f"[{k}]" if isinstance(k, int) else "." + k if k.isidentifier()
                                     else "[" + json.dumps(k, ensure_ascii=False) + "]" for k in path)
            def value(v):
                if v is ABSENT:
                    return {"missing": True}
                if isinstance(v, dict):
                    return {k: v[k] for k in IDENTIFIERS if k in v} or {"fields": sorted(v.keys())}
                return {"length": len(v)} if isinstance(v, list) else v
            first[stage] = {"path": location, "context": context, "reference": value(left), "comparison": value(right)}

    visit(left_science, right_science, (), {})
    return next(((s, first[s]) for s in STAGES if s in first), (None, None))


def candidate_sampling_issues(candidate, science, samples):
    actual = {(c["injection_id"], c["channel_id"], c.get("polarity")) for c in science["coverage"]
              if c.get("detector") == "MS" and c.get("status") == "acquired"}
    rows = injection_rows(candidate["samples"], "candidate outcomes")
    issues = []
    if rows.keys() != samples.keys():
        return ["Candidate outcomes do not cover the registered injections."]
    complete = {"paired_candidate", "ambiguous_pair", "no_qualifying_pair", "single_polarity_signal",
                "single_polarity_no_peak"}
    for injection, row in rows.items():
        if samples[injection].get("role", "reaction") != "reaction":
            if row.get("status") != "not_reaction":
                issues.append(f"{injection}: invalid candidate outcome for a reference injection.")
            continue
        states = row.get("target_statuses") or {}
        evidence = row.get("sampling_evidence") or {}
        if row.get("status") not in complete or not states or states.keys() != evidence.keys():
            issues.append(f"{injection}: incomplete candidate outcomes or target sampling evidence.")
        for target, sides in evidence.items():
            acquired = False
            if states.get(target) not in complete or sides.keys() != {"positive", "negative"}:
                issues.append(f"{injection}/{target}: incomplete target outcome.")
            for name, sign in (("positive", "+"), ("negative", "-")):
                side = sides.get(name, {})
                if side.get("status") == "ion_not_registered":
                    continue
                channels = side.get("channel_ids", [])
                if (side.get("status") == "acquired" and len(channels) == 1
                        and (injection, channels[0], sign) in actual):
                    acquired = True
                else:
                    issues.append(f"{injection}/{target}/{name}: requested target channel lacks acquired data.")
            if not acquired:
                issues.append(f"{injection}/{target}: no sampled target channel.")
    return issues


def target_response_issues(science, samples):
    from screen_targets import COMPONENTS, match

    observed = {}
    peaks = defaultdict(list)
    coverage = defaultdict(list)
    for row in science["observations"]:
        if row["detector"] == "UV":
            observed[row["observation_id"]] = row
            peaks[row["injection_id"]].append(row)
    for row in science["coverage"]:
        if row["detector"] == "UV":
            coverage[row["injection_id"]].append(row)
    issues = []
    reactions = {i for i, s in samples.items() if s.get("role", "reaction") == "reaction"}
    assessed = set()
    for target in science["target_screen"]["targets"]:
        name = target["target_id"]
        anchors = [observed.get(target.get("reference_observations", {}).get(k)) for k in COMPONENTS]
        if target.get("status") != "screened" or not target.get("ranking") or not all(anchors):
            issues.append(f"{name}: target response screen or reference observations incomplete.")
            continue
        expected_rows = {i for i in reactions if samples[i].get("method_id") == target["method_id"] and (
            "reaction_ids" not in target or samples[i].get("reaction_id") in target["reaction_ids"])}
        rows = injection_rows(target["rows"], f"{name} response rows")
        if expected_rows != rows.keys():
            issues.append(f"{name}: target response rows do not cover the applicable reactions.")
        for injection, row in rows.items():
            assessed.add(injection)
            matches = [match(ref, peaks[injection], coverage[injection]) for ref in anchors]
            matched = all(row.get(k + "_status") == state and row.get(k + "_observation_id")
                          == (peak["observation_id"] if peak else None)
                          for k, (peak, state) in zip(COMPONENTS, matches))
            (product, product_status), (standard, standard_status) = matches
            if (matched and product_status == "no_matched_peak" and standard_status == "matched"
                    and row.get("response") is None and row.get("status") == "undetermined"):
                continue
            if (not matched or product_status != "matched" or standard_status != "matched"
                    or row.get("status") != "screening_response" or row.get("response") != product["area"] / standard["area"]
                    or (product["left_rt_min"] < standard["right_rt_min"] and standard["left_rt_min"] < product["right_rt_min"])):
                issues.append(f"{injection}/{name}: unresolved target peak, internal standard or response.")
    if not reactions or assessed != reactions:
        issues.append("Target screen does not assess every registered reaction.")
    return issues


def qualification_issues(directory, science, receipt):
    from select_samples import selection_count

    directory = Path(directory)
    issues = []
    try:
        if science.get("status") != "complete" or receipt.get("errors"):
            issues.append("The requested workflow did not complete successfully.")
        samples = injection_rows(science["samples"], "registered injections")
        inputs = injection_rows(science["inputs"], "scientific inputs")
        raw = receipt.get("raw_sources")
        if (not isinstance(raw, dict) or raw.keys() != samples.keys() or inputs.keys() != samples.keys()
                or any(not valid_digest(h) or inputs[k]["source_sha256"] != h for k, h in raw.items())):
            issues.append("Direct RAW read and matching source digest required for every registered injection.")
        covered = {c["injection_id"] for c in science["coverage"] if c.get("channel_id") and c.get("status") in
                   {"acquired", "insufficient_points", "channel_not_sampled"}}
        if covered != samples.keys():
            issues.append("Channel coverage differs from registered injections.")
        if not isinstance(science["observations"], list) or not isinstance(science["failures"], list):
            issues.append("Missing peak observations or processing failure records.")
        elif science["failures"]:
            issues.append("Unresolved extraction failures in the scientific record.")
        tasks = set(science["task"])
        if not tasks or tasks - {"known_target", "candidate_comparison", "feature_tracking"}:
            issues.append("A requested task lacks a supported complete result.")
        language = receipt["language"]
        if language not in ("en", "zh"):
            raise ValueError("Missing supported delivery language.")
        def report(name, expected):
            if (directory / name).read_text(encoding="utf-8-sig") != expected:
                issues.append(f"{name} differs from the scientific record.")
        if "candidate_comparison" in tasks:
            from candidate_delivery import V1, V2, V3, validate_delivery
            candidate = science["candidate_comparison"]
            if candidate["status"] != "evaluated" or candidate.get("protocol") not in (V1, V2, V3):
                issues.append("Candidate comparison did not complete a supported protocol.")
            issues.extend(candidate_sampling_issues(candidate, science, samples))
            issues.extend(validate_delivery(directory, science, language=language))
        if "feature_tracking" in tasks:
            from check_delivery import tracking_report
            tracked = science["tracking"]
            groups = [g["group_id"] for g in tracked["groups"]]
            pairs = [(r["group_id"], r["injection_id"]) for r in tracked["matrix"]]
            if (tracked["task"] != "feature_tracking" or not isinstance(tracked["comparisons"], list)
                    or len(groups) != len(set(groups)) or len(pairs) != len(set(pairs))
                    or set(pairs) != {(g, i) for g in groups for i in samples}
                    or sorted(o["observation_id"] for o in tracked["observations"])
                    != sorted(o["observation_id"] for o in science["observations"])):
                issues.append("Tracking matrix or observation coverage is incomplete.")
            report("tracking_report.md", tracking_report(tracked, language=language))
        if "known_target" in tasks:
            issues.extend(target_response_issues(science, samples))
        selection = science["selection"]
        requested, count = selection_count(receipt["prompt"])
        if requested == "requested":
            chosen = [row["injection_id"] for row in selection["selected"]]
            if (selection.get("status") != "selected" or selection.get("requested_count") != count
                    or len(chosen) != count or len(set(chosen)) != count or not set(chosen) <= samples.keys()):
                issues.append("NMR sample selection is incomplete.")
        elif requested != "not_requested" or selection["status"] != "not_requested":
            issues.append("Sample selection differs from the recorded request.")
        if "known_target" in tasks or selection["status"] != "not_requested":
            from screening_report import screening_report
            report("target_screen.md", screening_report(science, language=language))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError, BadZipFile) as error:
        issues.append(f"Invalid scientific record or delivery: {error}")
    return issues
