"""Freeze evidence-led hypotheses, isolation decisions and sample-specific identification feedback."""

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def write_new(path, content):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def required(obj, key, choices=None):
    value = obj[key]
    if not isinstance(value, str) or not value.strip() or (choices and value not in choices):
        raise ValueError(f"Invalid {key}: {value!r}")
    return value


def rows(obj, key):
    values = obj[key]
    if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
        raise ValueError(f"{key} must be an array of objects.")
    return values


def index(items, key):
    by_id = {}
    for item in items:
        identifier = required(item, key)
        if identifier in by_id:
            raise ValueError(f"Duplicate {key}: {identifier}")
        by_id[identifier] = item
    return by_id


def tracking_records(tracking):
    if tracking.get("task") != "feature_tracking" or tracking.get("schema_version") != 1:
        raise ValueError("Expected feature_tracking schema_version 1.")
    groups = index(rows(tracking, "groups"), "group_id")
    obs = index(rows(tracking, "observations"), "observation_id")
    members = set()
    for gid, group in groups.items():
        ids = group["observation_ids"]
        if not isinstance(ids, list) or not ids:
            raise ValueError(f"{gid}: expected group members.")
        for oid in ids:
            if oid in members or oid not in obs or obs[oid].get("group_id") != gid:
                raise ValueError(f"{gid}: inconsistent group membership for {oid}.")
            members.add(oid)
    for oid, observation in obs.items():
        if observation.get("group_id") and oid not in members:
            raise ValueError(f"{oid}: missing group membership.")
    return groups, obs


def verify_history(review):
    if review.get("task") != "structure_hypothesis" or review.get("schema_version") != 1:
        raise ValueError("Expected structure_hypothesis schema_version 1.")
    history = rows(review, "revisions")
    if not history:
        raise ValueError("Review has no revisions.")
    parent = None
    for number, revision in enumerate(history, start=1):
        if (revision.get("revision") != number or revision.get("parent_sha256") != parent
                or revision.get("sha256") != digest({k: v for k, v in revision.items() if k != "sha256"})):
            raise ValueError(f"Broken revision history at revision {number}.")
        parent = revision["sha256"]
    return history


def candidate_evidence(candidate):
    required(candidate, "structure_or_class")
    required(candidate, "reaction_basis")
    required(candidate, "next_test")
    evidence = rows(candidate, "evidence")
    if not evidence:
        raise ValueError("Record the observation or source supporting each hypothesis.")
    for item in evidence:
        required(item, "kind", {"ms1", "uv", "rt", "hrms", "msms", "nmr", "standard",
                                "literature", "control", "reaction", "other"})
        required(item, "direction", {"supports", "contradicts", "ambiguous"})
        required(item, "source")
        required(item, "finding")


def isolation_action(feature, observed, has_identification, viable_candidate, pending):
    value = required(feature, "decision_value", {"high", "medium", "low"})
    material = required(feature, "material", {"available", "insufficient", "unknown"})
    separation = required(feature, "separation", {"resolved", "overlap", "unknown"})
    background = required(feature, "background", {"checked", "suspect", "unknown"})
    if pending:
        return "regroup_then_reassess"
    if has_identification:
        return "identified_in_selected_sample"
    if material == "insufficient" or value == "low":
        return "defer"
    if (not viable_candidate or not observed or observed.get("status") != "detected"
            or observed.get("match_status") == "ambiguous"
            or observed.get("area_status") == "unresolved_region_area"
            or material == "unknown"
            or separation != "resolved" or background != "checked"):
        return "collect_evidence"
    return "prioritize_isolation"


def build_review(tracking, assessment, previous=None):
    groups, obs = tracking_records(tracking)
    sources = index(tracking.get("inputs", []), "injection_id")

    def feedback_binding(oid):
        peak = obs[oid]
        source = sources.get(peak["injection_id"], {})
        group = groups[peak["group_id"]]
        return {
            "peak": {k: peak.get(k) for k in ("injection_id", "detector", "rt_min", "apex_scan", "apex_point_index")},
            "method": group["method_id"], "channel": group["channel_id"],
            "source_hashes": {k: v for k, v in source.items() if k == "sha256" or k.endswith("_sha256")},
        }

    history = verify_history(previous) if previous is not None else []
    required(assessment, "reason")
    features = index(rows(assessment, "features"), "group_id")
    if not features:
        raise ValueError("Select at least one feature for review.")
    candidate_names = {}
    events = []
    for revision in history:
        for oid, binding in revision.get("feedback_observations", {}).items():
            if oid in obs and feedback_binding(oid) != binding:
                raise ValueError(f"{oid}: source or peak identity changed; use distinct observation IDs for another acquisition.")
        for feature in revision["assessment"]["features"]:
            for candidate in feature["candidates"]:
                candidate_names[candidate["candidate_id"]] = candidate["structure_or_class"]
        events.extend(revision["assessment"].get("feedback", []))

    candidates_by_group = {}
    for gid, feature in features.items():
        if gid not in groups:
            raise ValueError(f"Unknown review group {gid}.")
        required(feature, "sample_reason")
        required(feature, "reaction_source")
        required(feature, "spectrum_source")
        required(feature, "literature_review")
        if "novelty_assessment" in feature:
            required(feature, "novelty_assessment", {"unassessed", "precedent_found", "no_close_precedent_in_search"})
        if "expected_novelty" in feature:
            novelty = required(feature, "expected_novelty", {"high", "medium", "low", "unassessed"})
            if novelty != "unassessed":
                required(feature, "novelty_reason")
        required(feature, "next_action")
        candidates = index(rows(feature, "candidates"), "candidate_id")
        candidates_by_group[gid] = candidates
        for cid, candidate in candidates.items():
            candidate_evidence(candidate)
            name = candidate["structure_or_class"]
            if candidate_names.get(cid, name) != name:
                raise ValueError(f"{cid}: assign a new candidate_id for a changed structure.")
            candidate_names[cid] = name

    new_events = rows(assessment, "feedback") if "feedback" in assessment else []
    ids = {event["event_id"] for event in events}
    for event in new_events:
        eid = required(event, "event_id")
        oid = required(event, "observation_id")
        cid = required(event, "candidate_id")
        if eid in ids or oid not in obs or cid not in candidates_by_group.get(obs[oid].get("group_id"), {}):
            raise ValueError(f"{eid}: duplicate event or missing observation / candidate in its group.")
        ids.add(eid)
        outcome = required(event, "outcome", {"supported", "rejected", "inconclusive", "identified"})
        method = required(event, "method")
        required(event, "source")
        required(event, "finding")
        if outcome == "identified":
            if method == "other_orthogonal":
                required(event, "alternatives_excluded")
                required(event, "limitations")
            elif method not in {"isolated_nmr", "authentic_standard", "single_crystal_xrd"}:
                raise ValueError(f"{eid}: identified requires diagnostic structural evidence.")
        if "assignments" in event:
            assignments = event["assignments"]
            if not isinstance(assignments, dict) or not assignments:
                raise ValueError(f"{eid}: expected nonempty observation-to-group assignments.")
            for member, group in assignments.items():
                if member not in obs or not isinstance(group, str) or not group.strip():
                    raise ValueError(f"{eid}: invalid proposed reassignment for {member}.")
    events.extend(new_events)

    # 鉴定结果绑定实际观测，重分组后仍然跟随原进样的峰。
    latest = {}
    assignments = {}
    for event in events:
        latest[(event["observation_id"], event["candidate_id"])] = event
        assignments.update(event.get("assignments", {}))
    identified_by_observation = {}
    for (oid, cid), event in latest.items():
        if event["outcome"] == "identified":
            if oid in identified_by_observation:
                raise ValueError(f"{oid}: conflicting identifications; resolve competing structures or split observations.")
            identified_by_observation[oid] = cid
    pending = {oid: gid for oid, gid in assignments.items() if obs.get(oid, {}).get("group_id") != gid}
    affected = set(pending.values()) | {obs[oid].get("group_id") for oid in pending if oid in obs}
    queue = []
    for gid, feature in features.items():
        oid = feature.get("selected_observation_id")
        selected = obs.get(oid)
        if oid is not None and (not selected or selected.get("group_id") != gid
                                or selected.get("role") not in {"reaction", "sample"}):
            raise ValueError(f"{gid}: select a reaction observation in this group, or null.")
        candidates = candidates_by_group[gid]
        results = []
        for cid in candidates:
            matched = [event for (obs_id, key), event in latest.items()
                       if key == cid and obs_id in groups[gid]["observation_ids"]]
            state = latest.get((oid, cid), {}).get("outcome", "hypothesis")
            results.append({"candidate_id": cid, "status_in_selected_sample": state, "feedback_by_observation": matched})
        priority = ["identified", "supported", "hypothesis", "inconclusive", "rejected"]
        results.sort(key=lambda result: priority.index(result["status_in_selected_sample"]))
        identified = identified_by_observation.get(oid)
        if identified and identified not in candidates:
            raise ValueError(f"{gid}: include the identified candidate {identified} for {oid}, or revise its feedback.")
        viable = any(result["status_in_selected_sample"] != "rejected" and
                     (result["status_in_selected_sample"] in {"identified", "supported"} or
                      any(item["direction"] != "contradicts" for item in candidates[result["candidate_id"]]["evidence"]))
                     for result in results)
        action = isolation_action(feature, selected, identified, viable, gid in affected)
        queue.append({"group_id": gid, "action": action, "decision_value": feature["decision_value"],
                      "expected_novelty": feature.get("expected_novelty", "unassessed"),
                      "selected_observation_id": oid, "selected_injection_id": selected["injection_id"] if selected else None,
                      "candidates": results})
    actions = ["prioritize_isolation", "collect_evidence", "regroup_then_reassess",
               "defer", "identified_in_selected_sample"]
    novelty_order = ["high", "medium", "low", "unassessed"]
    queue.sort(key=lambda r: (actions.index(r["action"]), novelty_order.index(r["expected_novelty"]),
                              ["high", "medium", "low"].index(r["decision_value"]),
                              r["group_id"]))
    revision = {"revision": len(history) + 1, "parent_sha256": history[-1]["sha256"] if history else None,
                "tracking_sha256": digest(tracking), "assessment": assessment, "queue": queue,
                "feedback_observations": {oid: feedback_binding(oid) for event in new_events
                                          for oid in [event["observation_id"], *event.get("assignments", {})]},
                "pending_assignments": pending, "withhold_comparison_groups": sorted(affected - {None}),
                "unreviewed_groups": sorted(groups.keys() - features.keys())}
    revision["sha256"] = digest(revision)
    return {"task": "structure_hypothesis", "schema_version": 1, "revisions": deepcopy([*history, revision])}


def verify_review(review, tracking):
    history = verify_history(review)
    current = history[-1]
    prior = {**review, "revisions": history[:-1]} if len(history) > 1 else None
    if build_review(tracking, current["assessment"], prior) != review:
        raise ValueError("Review does not replay against supplied tracking data and earlier revisions.")
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tracking", type=Path)
    parser.add_argument("assessment", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    try:
        previous = read_json(args.previous) if args.previous else None
        review = build_review(read_json(args.tracking), read_json(args.assessment), previous)
        write_new(args.output, json.dumps(review, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
