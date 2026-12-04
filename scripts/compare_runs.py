"""Compare two run directories against their recorded artifact hashes."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
from uuid import UUID
from zipfile import BadZipFile


DECISIONS = "decision_lock.json"
ANCHORS = "support/neighbor_anchor_audit.json"
RECORDS = {"selected.json", DECISIONS, ANCHORS}
DIAGNOSTIC_FIELDS = {
    DECISIONS: {"phase_cosine", "spectrum_cosine"},
    ANCHORS: {
        "anchor_above_valley_fraction",
        "anchor_signal",
        "neighbor_peak_signal",
        "valley_signal",
    },
}


def unique_keys(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return values


def read_json(path):
    with path.open(encoding="utf-8-sig") as stream:
        return json.load(stream, object_pairs_hook=unique_keys)


def record_digest(data):
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_run(directory):
    manifest = directory / "result_manifest.json"
    receipt = directory / "run_receipt.json"
    if manifest.is_file():
        hashes = read_json(manifest)
    else:
        hashes = read_json(receipt)["fresh_artifact_sha256"]
    partial = not manifest.is_file() and not (directory / "scans").exists()
    return hashes, verify_artifact_hashes(directory, hashes, allow_missing=partial)


def verify_artifact_hashes(directory, hashes, *, allow_missing=False):
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError(f"{directory}: expected a nonempty artifact map")

    checked = set()
    for name, digest in sorted(hashes.items()):
        member = PurePosixPath(name)
        if (
            not member.parts
            or member.is_absolute()
            or any(":" in part or chr(92) in part or part == ".." for part in member.parts)
            or member.as_posix() != name
        ):
            raise ValueError(f"{directory}: unexpected artifact path {name}")
        if not valid_digest(digest):
            raise ValueError(f"{directory}: invalid SHA-256 for {name}")
        path = directory / name
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError(f"{directory}: artifact is outside the run directory: {name}")
        if not path.is_file():
            if name in RECORDS or not allow_missing:
                raise ValueError(f"{directory}: missing {name}")
            continue
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != digest:
            raise ValueError(f"{directory}: hash mismatch for {name}")
        checked.add(name)
    return checked


def json_differences(left, right, path=()):
    if type(left) is type(right):
        if isinstance(left, dict) and left.keys() == right.keys():
            for key in sorted(left):
                yield from json_differences(left[key], right[key], path + (key,))
            return
        if isinstance(left, list) and len(left) == len(right):
            for index, (a, b) in enumerate(zip(left, right)):
                yield from json_differences(a, b, path + (index,))
            return
        if left == right:
            return
    yield path, left, right


def compare(reference, comparison):
    left, left_checked = check_run(reference)
    right, right_checked = check_run(comparison)
    changed = sorted(name for name in left.keys() | right.keys() if left.get(name) != right.get(name))
    matching_scans = {name for name in (left.keys() & right.keys()) - set(changed) if name.startswith("scans/")}
    details = {}
    for name in sorted(RECORDS & set(changed) & left_checked & right_checked):
        diagnostic = Counter()
        other = Counter()
        paths = []
        for path, a, b in json_differences(read_json(reference / name), read_json(comparison / name)):
            fields = [part for part in path if isinstance(part, str) and not part.isdecimal()]
            field = fields[-1] if fields else "(structure)"
            if isinstance(a, float) and isinstance(b, float) and field in DIAGNOSTIC_FIELDS.get(name, ()):
                diagnostic[field] += 1
            else:
                other[field] += 1
                if len(paths) < 12:
                    paths.append("/" + "/".join(str(part) for part in path))
        details[name] = {
            "diagnostic_value_changes": dict(diagnostic),
            "other_field_changes": dict(other),
            "first_other_paths": paths,
        }
    return {
        "recorded_hashes_equal": not changed,
        "reference_recorded_artifacts": len(left),
        "comparison_recorded_artifacts": len(right),
        "matching_scan_hashes": len(matching_scans),
        "matching_scan_files_verified_on_both_sides": len(matching_scans & left_checked & right_checked),
        "reference_files_verified": len(left_checked),
        "comparison_files_verified": len(right_checked),
        "different_artifacts": changed,
        "record_differences": details,
    }


SCIENTIFIC_FIELDS = {"schema", "task", "status", "inputs", "samples", "observations",
                     "tracking", "target_screen", "selection", "limitations"}


def scientific_json(path):
    path = Path(path)
    if path.is_dir():
        path = path / "scientific.json"

    data = read_json(path)
    if not isinstance(data, dict) or data.get("schema") != "uplc-first-analysis-v1":
        raise ValueError("unsupported scientific record schema")
    missing = sorted(SCIENTIFIC_FIELDS - data.keys())
    if missing:
        raise ValueError(f"missing scientific fields: {', '.join(missing)}")
    if data["status"] not in ("complete", "partial", "needs_information", "failed"):
        raise ValueError("unknown scientific completion status")
    if data["status"] == "complete":
        samples = injection_rows(data["samples"], "registered samples")
        inputs = injection_rows(data["inputs"], "scientific inputs")
        if inputs.keys() != samples.keys() or any(not valid_digest(row.get("source_sha256")) for row in inputs.values()):
            raise ValueError("complete record requires a source digest for every registered injection")
    return data, record_digest(data)


def value_difference(a, b, path="$"):
    def difference(field, left, right):
        return {"path": field, "reference": left, "comparison": right}

    if type(a) is not type(b):
        return difference(path, a, b)
    if isinstance(a, dict):
        for k in sorted(a.keys() | b.keys()):
            field = path + ("." + k if k.isidentifier() else "[" + json.dumps(k, ensure_ascii=False) + "]")
            if k not in a or k not in b:
                return difference(field, a.get(k, {"missing_field": True}), b.get(k, {"missing_field": True}))
            changed = value_difference(a[k], b[k], field)
            if changed is not None:
                return changed
    elif isinstance(a, list):
        for i, (left, right) in enumerate(zip(a, b)):
            changed = value_difference(left, right, f"{path}[{i}]")
            if changed is not None:
                return changed
        if len(a) != len(b):
            i = min(len(a), len(b))
            return difference(f"{path}[{i}]", a[i] if i < len(a) else {"missing_element": True},
                              b[i] if i < len(b) else {"missing_element": True})
    elif a != b or isinstance(a, float) and a.hex() != b.hex():
        return difference(path, a, b)
    return None


def first_scientific_difference(a, b, path="$"):
    difference = value_difference(a, b, path)
    return difference["path"] if difference else None


def receipt_diagnostics(reference, comparison):
    diagnostics = {}
    records = []
    for name, source in (("reference", reference), ("comparison", comparison)):
        source = Path(source)
        directory = source if source.is_dir() else source.parent if source.name == "scientific.json" else None
        data = {}
        status = "not_recorded"
        if directory is not None:
            try:
                data = read_json(directory / "run_receipt.json")
                if not isinstance(data, dict):
                    raise ValueError("invalid run receipt")
                status = "available"
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                data = {}
                status = "invalid"
        diagnostics[name + "_receipt"] = status
        records.append(data)
    for field in ("prompt", "method_input_sha256", "engine_sha256", "software", "python", "reader_dlls"):
        a, b = (r.get(field) for r in records)
        present = all(isinstance(v, str if field in ("prompt", "method_input_sha256") else dict) and v for v in (a, b))
        if present and field == "reader_dlls":
            present = all(isinstance(group, dict) and group and
                          all(isinstance(dll, dict) and dll.get("sha256") for dll in group.values())
                          for table in (a, b) for group in table.values())
        diagnostics[field] = ("equal" if a == b else "different") if present else "not_recorded"
    return diagnostics


def scientific_diff(reference, comparison):
    """Compare the full path-independent scientific records from two completed or partial analyses."""
    directories = all(Path(source).is_dir() for source in (reference, comparison))
    result = {"scientific_values_equal": None, "first_difference": None, "exit_code": 2,
              "scope": "independent_runs" if directories else "scientific_records",
              "receipt_diagnostics": receipt_diagnostics(reference, comparison)}
    records = []
    for name, source in (("reference", reference), ("comparison", comparison)):
        try:
            data, digest = scientific_json(source)
        except (OSError, ValueError, UnicodeError) as exc:
            result.update({name + "_status": "invalid", name + "_sha256": None, name + "_error": str(exc)})
        else:
            result.update({name + "_status": data["status"], name + "_sha256": digest})
            records.append(data)
    if len(records) != 2:
        return result
    equal = result["reference_sha256"] == result["comparison_sha256"]
    result["scientific_values_equal"] = equal
    if not equal:
        result["first_difference"] = first_scientific_difference(*records)
    if directories:
        receipts = []
        for label, path, science in zip(("reference", "comparison"), (reference, comparison), records):
            try:
                receipts.append(bound_receipt(Path(path), science, result[label + "_sha256"]))
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                result[label + "_error"] = str(error)
        if len(receipts) != 2:
            return result
        left, right = receipts
        if UUID(left["run_id"]) == UUID(right["run_id"]):
            result["reason"] = "distinct independent runs are required"
            return result
        for field in ("method_input_sha256", "engine_sha256", "python", "software", "reader_dlls"):
            difference = first_scientific_difference(left.get(field), right.get(field), field)
            if difference is not None:
                result["method_difference"] = difference
                return result
    if any(r["status"] == "complete" for r in records):
        result["exit_code"] = 0 if equal else 1
    return result


def valid_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def injection_rows(rows, label):
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"missing {label}")
    indexed = {}
    for row in rows:
        key = row.get("injection_id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key or key in indexed:
            raise ValueError(f"invalid or duplicate injection in {label}")
        indexed[key] = row
    return indexed


def bound_receipt(directory, science, digest):
    """Bind a run to its saved normalized method, scientific record and execution environment."""
    receipt = read_json(directory / "run_receipt.json")
    if not isinstance(receipt, dict) or receipt.get("scientific_sha256") != digest:
        raise ValueError("missing receipt binding or scientific digest mismatch")
    if "artifacts_sha256" in receipt:
        hashes = receipt["artifacts_sha256"]
        required = {"scientific.json", "input_review.json", "batch.json"}
        if not isinstance(hashes, dict) or not required.issubset(hashes) or "run_receipt.json" in hashes:
            raise ValueError("incomplete or invalid run artifact map")
        verify_artifact_hashes(directory, hashes)
    if UUID(receipt.get("run_id", "")).version != 4:
        raise ValueError("missing or invalid run identity")
    engine = receipt.get("engine_sha256")
    if (not valid_digest(receipt.get("method_input_sha256")) or not isinstance(engine, dict)
            or "first_analysis.py" not in engine or not all(valid_digest(v) for v in engine.values())):
        raise ValueError("missing analysis method or engine fingerprints")
    review = read_json(directory / "input_review.json")
    fields = review["fields"]
    fingerprint = record_digest(fields)
    if (review.get("schema") != "uplc-input-review-v1" or fingerprint != review.get("method_input_sha256")
            or fingerprint != receipt["method_input_sha256"]):
        raise ValueError("normalized input review differs from the recorded method fingerprint")
    if review["prompt"] != receipt.get("prompt") or not isinstance(review["prompt"], str) or not review["prompt"].strip():
        raise ValueError("original request differs between input review and run receipt")
    if sorted(science["task"]) != fields["tasks"]:
        raise ValueError("scientific tasks differ from the reviewed tasks")
    registered = injection_rows(fields["samples"], "reviewed samples")
    if registered.keys() != injection_rows(science["samples"], "registered samples").keys():
        raise ValueError("scientific samples differ from the reviewed injections")
    if science["status"] in {"partial", "complete"}:
        versions = receipt.get("software") or {}
        python = receipt.get("python") or {}
        if not all(versions.get(k) for k in ("numpy", "scipy")) or not all(python.get(k) for k in ("implementation", "version")):
            raise ValueError("incomplete Python or numerical library provenance")
        inputs = injection_rows(science["inputs"], "scientific inputs")
        expected_raw = {key: inputs[key]["source_sha256"] for key in registered.keys() & inputs.keys()
                        if registered[key].get("format") in ("raw", "waters_raw")}
        raw = receipt.get("raw_sources")
        readers = receipt.get("reader_dlls")
        if (raw != expected_raw or not isinstance(readers, dict) or readers.keys() != expected_raw.keys()
                or any(not dlls or any(not valid_digest(info.get("sha256")) for info in dlls.values())
                       for dlls in readers.values())):
            raise ValueError("incomplete RAW source or reader provenance")
    return receipt


def qualification_run(directory):
    """Verify one delivered candidate screen against its independent first-analysis receipt."""
    science, digest = scientific_json(directory)
    receipt = bound_receipt(directory, science, digest)
    if not valid_digest(receipt.get("machine_id")):
        raise ValueError("missing or invalid self-reported machine identity")
    samples = injection_rows(science["samples"], "registered samples")
    inputs = injection_rows(science["inputs"], "scientific inputs")
    raw = receipt.get("raw_sources")
    if (not isinstance(raw, dict) or raw.keys() != samples.keys() or inputs.keys() != samples.keys()
            or any(not valid_digest(h) or inputs[key].get("source_sha256") != h for key, h in raw.items())):
        raise ValueError("fresh RAW read and source digest required for every registered injection")
    if science["status"] not in {"partial", "complete"} or receipt.get("errors") or science.get("failures") is None:
        raise ValueError("unavailable first analysis or missing acquisition failure record")
    # Per-channel failures outside the candidate protocol can coexist with evaluated target channels.
    if any(not row.get("channel_id") or row.get("status") not in
           {"channel_processing_failed", "channel_not_sampled", "insufficient_points"} for row in science["failures"]):
        raise ValueError("one or more injections failed extraction")
    candidate = science.get("candidate_comparison")
    if not isinstance(candidate, dict) or candidate.get("status") != "evaluated":
        raise ValueError("candidate protocol was not evaluated")
    if not candidate.get("protocol") or not isinstance(candidate.get("parameters"), dict):
        raise ValueError("missing candidate protocol or parameters")
    screened = injection_rows(candidate.get("samples"), "candidate sample outcomes")
    if screened.keys() != samples.keys():
        raise ValueError("candidate screen does not cover the registered samples")
    evaluated = {"paired_candidate", "ambiguous_pair", "no_qualifying_pair",
                 "target_not_sampled", "insufficient_target_sampling"}
    if candidate["protocol"] in ("dual-polarity-candidates-v2", "dual-polarity-candidates-v3"):
        evaluated.update(("single_polarity_signal", "single_polarity_no_peak"))
        for key, row in screened.items():
            if samples[key].get("role", "reaction") != "reaction":
                continue
            evidence = row["sampling_evidence"]
            if not evidence or evidence.keys() != row["target_statuses"].keys() or any(
                    set(sides) != {"positive", "negative"} for sides in evidence.values()):
                raise ValueError(f"{key}: incomplete target/polarity sampling evidence")
    statuses = Counter(row.get("status") for row in screened.values())
    if (not set(statuses) & evaluated or any(
        row.get("status") not in (evaluated if samples[key].get("role", "reaction") == "reaction" else {"not_reaction"})
        for key, row in screened.items()
    )):
        raise ValueError(f"incomplete candidate screening: {dict(statuses)}")
    if (not isinstance(candidate.get("groups"), list) or not isinstance(candidate.get("summary"), dict)
            or candidate["summary"].get("injections") != len(samples)):
        raise ValueError("incomplete candidate group or summary record")
    return science, receipt, candidate


def cross_machine_diff(reference, comparison):
    """Qualify final candidate conclusions using first-analysis receipts and actual delivery files."""
    from candidate_delivery import V1, V2, V3, candidate_tables, sampling_counts, validate_delivery

    result = {"scope": "candidate_comparison", "status": "unverified", "exit_code": 2,
              "qualification_scope": "Reproducibility of registered candidate-screen outcomes and the delivered results workbook and summary.",
              "outside_scope": ["chemical identity", "calibrated yield", "reproducible condition advantage", "PDF spectrum interpretation"],
              "provenance": "Distinct machines and runs are self-reported by the first-analysis receipts."}
    runs = []
    for label, path in (("reference", reference), ("comparison", comparison)):
        try:
            run = qualification_run(Path(path))
            science, receipt, candidate = run
            target_statuses = Counter(row.get("status", "unknown") for row in science["target_screen"].get("targets", []))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, BadZipFile) as error:
            result[label + "_error"] = str(error)
        else:
            result[label] = {"scientific_status": science["status"], "target_screen_statuses": dict(target_statuses),
                "candidate_protocol": candidate["protocol"], "candidate_status": candidate["status"], "raw_injections": len(receipt["raw_sources"])}
            runs.append(run)
    if len(runs) != 2:
        return result
    (left, a, one), (right, b, two) = runs
    if a["machine_id"] == b["machine_id"] or UUID(a["run_id"]) == UUID(b["run_id"]):
        result["reason"] = "distinct machines and independent runs are required"
        return result
    if a["raw_sources"] != b["raw_sources"]:
        result["status"] = "source_mismatch"
        result["first_difference"] = first_scientific_difference(a["raw_sources"], b["raw_sources"])
        return result
    for field, lhs, rhs in (
        ("method_input_sha256", a["method_input_sha256"], b["method_input_sha256"]),
        ("engine_sha256", a["engine_sha256"], b["engine_sha256"]),
        ("python", a["python"], b["python"]),
        ("software", a["software"], b["software"]),
        ("reader_dlls", a["reader_dlls"], b["reader_dlls"]),
        ("protocol", one["protocol"], two["protocol"]),
        ("parameters", one["parameters"], two["parameters"]),
    ):
        changed = first_scientific_difference(lhs, rhs, field)
        if changed is not None:
            result.update(status="method_mismatch", first_difference=changed)
            return result
    if one["protocol"] not in (V1, V2, V3):
        result["reason"] = "unsupported candidate protocol"
        return result
    tables = []
    for label, path, science in (("reference", reference, left), ("comparison", comparison, right)):
        try:
            errors = validate_delivery(path, science)
            if errors:
                raise ValueError("invalid candidate delivery: " + "; ".join(errors[:5]))
            tables.append(candidate_tables(science))
            if one["protocol"] in (V2, V3):
                counts = sampling_counts(science["candidate_comparison"])
                result[label]["sampling_by_injection_target_polarity"] = dict(counts)
                result[label]["sampling_scope"] = ("sampled_target_channels" if counts["acquired"] else
                                                  "coverage_only_no_scoreable_target_channels")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, BadZipFile) as error:
            result[label + "_error"] = str(error)
    if len(tables) != 2:
        return result
    changed = first_scientific_difference(one, two, "$.candidate_comparison")
    if changed is None:
        changed = first_scientific_difference(*tables, path="$.published_tables")
    result.update(status="conclusions_differ" if changed else "verified", exit_code=1 if changed else 0,
                  first_difference=changed, scientific_values_equal=a["scientific_sha256"] == b["scientific_sha256"])
    return result


def review_requirements(review):
    """Identify what needs clarification, independently of wording or local paths."""
    issues = []
    for task, report in review.get("preflight", {}).items():
        for row in report["missing"]:
            issues.append({"task": task, "scope": row["scope"], "item": row["item"]})
    for kind in ("conflicts", "requested_outputs"):
        for row in review.get(kind, []):
            issues.append({"kind": kind, **{k: v for k, v in row.items() if k in
                          {"scope", "item", "field", "reason", "injection_id", "reaction_id", "values",
                           "value", "existing_value", "requested_value"}}})
    if "source_issue" in review:
        source = review["source_issue"]
        issues.append({k: source[k] for k in ("scope", "item", "reason") if k in source})
    elif "fields" not in review and review["status"] == "needs_information":
        issues.append({"scope": "batch", "item": "input_source"})
    elif not review["tasks"]:
        issues.append({"scope": "batch", "item": "task"})
    return sorted(issues, key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False))


def verify_raw_inventory(history, review, science, receipt):
    paths = review.get("source_inventory_paths")
    if not isinstance(paths, dict) or paths.keys() != injection_rows(science["samples"], "workflow samples").keys():
        raise ValueError("Missing original input path for registered injections.")
    inventory = history["inventory"]
    acquisitions = {r["path"]: hashlib.sha256() for r in inventory
                    if r["type"] == "directory" and PurePosixPath(r["path"]).suffix.lower() == ".raw"}
    if not acquisitions or len(paths) != len(acquisitions) or set(paths.values()) != acquisitions.keys():
        raise ValueError("Each registered injection must map to a distinct original RAW acquisition and cover the input batch.")
    nonempty = set()
    for row in inventory:
        if row["type"] == "file":
            member = PurePosixPath(row["path"])
            raw = next((parent for parent in member.parents if parent.as_posix() in acquisitions), None)
            if raw:
                relative = member.relative_to(raw).as_posix()
                acquisitions[raw.as_posix()].update(relative.encode("utf-8") + bytes([0]) + bytes.fromhex(row["sha256"]))
                nonempty.add(raw.as_posix())
    for key, name in paths.items():
        if name not in nonempty or receipt["raw_sources"].get(key) != acquisitions[name].hexdigest():
            raise ValueError(f"{key}: RAW digest differs from the original input inventory at {name}")


def load_workflow_history(path):
    from workflow_history import validate_history

    history = read_json(path / "workflow_history.json")
    validate_history(history)
    if not valid_digest(history.get("machine_id")):
        raise ValueError("no recorded workstation identity")
    last = history["rounds"][-1]
    review = read_json(path / "input_review.json")
    if record_digest(last["review"]) != record_digest(review):
        raise ValueError("saved input review differs from final workflow round")
    return history


def load_workflow_result(path, history):
    last = history["rounds"][-1]
    review = last["review"]
    science_path, receipt_path = path / "scientific.json", path / "run_receipt.json"
    if not science_path.exists() and not receipt_path.exists():
        if review["status"] == "ready" and not last["prepare_only"]:
            raise ValueError("analysis expected but scientific record and receipt are missing")
        return None, None
    if last["prepare_only"] or review["status"] != "ready":
        raise ValueError("scientific artifacts published for a pending or prepare-only round")
    science, digest = scientific_json(path)
    receipt = bound_receipt(path, science, digest)
    if (receipt.get("workflow_session_id") != history["session_id"]
            or receipt.get("workflow_round_id") != last["round_id"]
            or receipt.get("workflow_head_sha256") != history["head_sha256"]
            or receipt["machine_id"] != history["machine_id"]
            or receipt["engine_sha256"] != history["engine_sha256"]
            or "workflow_history.json" not in receipt.get("artifacts_sha256", {})):
        raise ValueError("analysis receipt is not bound to its workstation and final workflow round")
    if science["status"] == "complete":
        verify_raw_inventory(history, review, science, receipt)
    return science, receipt


def whole_workflow_diff(reference, comparison):
    """Check the complete sequence from original inputs to qualified results on independent workstations."""
    from workflow_results import compare_results, qualification_issues

    paths = [Path(reference), Path(comparison)]
    result = {"scope": "whole_workflow", "status": "unverified", "exit_code": 2,
              "first_difference": None, "stage": "provenance",
              "provenance": "Workstations and runs are self-reported; this checks reproducibility, not blind accuracy."}
    histories = []
    for side, path in zip(("reference", "comparison"), paths):
        try:
            history = load_workflow_history(path)
            rounds = history["rounds"]
            review = rounds[-1]["review"]
            result[side] = {"rounds": len(rounds), "tasks": review["tasks"], "review_status": review["status"],
                            "scientific_status": None,
                            "pending": review_requirements(review)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            result[side + "_error"] = str(error)
        else:
            histories.append(history)
    if len(histories) != 2:
        return result
    left, right = histories

    def compare_stage(stage, one, two, path, *, comparable=True):
        difference = value_difference(one, two, path)
        if difference:
            result.update(stage=stage, first_difference=difference,
                          status="different" if comparable else "unverified", exit_code=1 if comparable else 2)
        return difference

    for field in ("machine_id", "session_id"):
        if left[field] == right[field]:
            result["reason"] = f"distinct {field} values required"
            return result
    if {r["round_id"] for r in left["rounds"]} & {r["round_id"] for r in right["rounds"]}:
        result["reason"] = "distinct preparation rounds required"
        return result
    for field in ("prompt", "inventory", "engine_sha256"):
        if compare_stage("environment" if field == "engine_sha256" else "input", left[field], right[field],
                         "$." + field, comparable=False):
            return result
    for n, (one, two) in enumerate(zip(left["rounds"], right["rounds"]), 1):
        prefix = f"$.rounds[{n-1}]"
        if compare_stage("request", one["answer"], two["answer"], prefix + ".answer", comparable=False):
            return result
        u, v = one["review"], two["review"]
        for stage, key, x, y in (
                ("task", "tasks", sorted(u["tasks"]), sorted(v["tasks"])),
                ("clarification", "missing", review_requirements(u), review_requirements(v)),
                ("clarification", "status", u["status"], v["status"]),
                ("samples", "source_inventory_paths", u.get("source_inventory_paths"), v.get("source_inventory_paths")),
                ("normalization", "fields", u.get("fields"), v.get("fields"))):
            if compare_stage(stage, x, y, prefix + ".review." + key):
                return result
    if compare_stage("clarification", len(left["rounds"]), len(right["rounds"]), "$.round_count", comparable=False):
        return result
    runs = []
    for side, path, history in zip(("reference", "comparison"), paths, histories):
        try:
            science, receipt = load_workflow_result(path, history)
            result[side]["scientific_status"] = science["status"] if science else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            result[side + "_error"] = str(error)
        else:
            runs.append((science, receipt))
    if len(runs) != 2:
        return result
    (a, ar), (b, br) = runs
    if not a or not b:
        left_state, right_state = result["reference"], result["comparison"]
        if a or b:
            compare_stage("execution", left_state["scientific_status"], right_state["scientific_status"],
                          "$.scientific.status", comparable=False)
        elif left_state["review_status"] == "needs_information":
            result.update(stage="clarification", status="needs_information")
        else:
            result.update(stage="execution", status="prepared_only")
        return result
    if UUID(ar["run_id"]) == UUID(br["run_id"]):
        result["reason"] = "distinct analysis runs required"
        return result
    for field in ("python", "software", "reader_dlls", "raw_sources"):
        if compare_stage("input" if field == "raw_sources" else "environment", ar.get(field), br.get(field),
                         "$.receipt." + field, comparable=False):
            return result
    stage, difference = compare_results({**a, "task": sorted(a["task"])}, {**b, "task": sorted(b["task"])})
    if a["status"] != "complete" or b["status"] != "complete":
        result.update(stage=stage or "execution", status="partial", first_difference=difference)
        return result
    if difference:
        result.update(stage=stage, first_difference=difference, status="different", exit_code=1)
        return result
    for side, path, science, receipt in zip(("reference", "comparison"), paths, (a, b), (ar, br)):
        try:
            issues = qualification_issues(path, science, receipt)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, BadZipFile) as error:
            issues = [str(error)]
        if issues:
            result[side + "_issues"] = issues
    if "reference_issues" in result or "comparison_issues" in result:
        result["stage"] = "qualification"
        return result
    result.update(stage="complete", status="verified", exit_code=0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scientific", action="store_true",
                       help="compare scientific.json records from independent first analyses")
    modes.add_argument("--cross-machine", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--whole-workflow", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("reference", type=Path)
    parser.add_argument("comparison", type=Path)
    args = parser.parse_args()
    if args.scientific or args.cross_machine or args.whole_workflow:
        compare_mode = whole_workflow_diff if args.whole_workflow else cross_machine_diff if args.cross_machine else scientific_diff
        result = compare_mode(args.reference, args.comparison)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result["exit_code"]
    try:
        result = compare(args.reference, args.comparison)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["recorded_hashes_equal"] else 1


if __name__ == "__main__":
    sys.exit(main())
