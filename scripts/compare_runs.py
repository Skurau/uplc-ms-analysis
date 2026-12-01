"""Compare two run directories against their recorded artifact hashes."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys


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


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def check_run(directory):
    manifest = directory / "result_manifest.json"
    receipt = directory / "run_receipt.json"
    if manifest.is_file():
        hashes = read_json(manifest)
    else:
        hashes = read_json(receipt)["fresh_artifact_sha256"]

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
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise ValueError(f"{directory}: invalid SHA-256 for {name}")
        path = directory / name
        if not path.is_file():
            if name in RECORDS or manifest.is_file() or (directory / "scans").exists():
                raise ValueError(f"{directory}: missing {name}")
            continue
        with path.open("rb") as stream:
            sha256 = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                sha256.update(chunk)
        if sha256.hexdigest() != digest:
            raise ValueError(f"{directory}: hash mismatch for {name}")
        checked.add(name)
    return hashes, checked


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("comparison", type=Path)
    args = parser.parse_args()
    try:
        result = compare(args.reference, args.comparison)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["recorded_hashes_equal"] else 1


if __name__ == "__main__":
    sys.exit(main())
