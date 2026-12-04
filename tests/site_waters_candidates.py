"""Optional Waters RAW candidate regression for an explicitly selected subset."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from batch_sources import load_batch
from candidate_delivery import validate_delivery
from first_analysis import acquisition_hash


def verify(args):
    batch, root = load_batch(args.source)
    ids = set(args.injection or [])
    samples = [s.copy() for s in batch["samples"] if
               (s.get("reaction_id") == args.reaction if args.reaction else s["injection_id"] in ids)]
    if not samples or ids and {s["injection_id"] for s in samples} != ids:
        raise ValueError("No matching samples or incomplete injection list in the supplied map.")
    raw = {}
    for sample in samples:
        path = (root / (sample.get("path") or sample["data_file"])).resolve(strict=True)
        if path.suffix.lower() != ".raw" or not path.is_dir():
            raise ValueError(f"Expected a Waters RAW acquisition: {path}")
        sample.pop("path", None)
        sample.update(data_file=str(path), format="waters_raw")
        raw[sample["injection_id"]] = path
    hashes = {i: acquisition_hash(path) for i, path in raw.items()}
    reactions = {s.get("reaction_id") for s in samples}
    subset = dict(batch, samples=samples, reactions={r: v for r, v in batch.get("reactions", {}).items() if r in reactions},
                  targets=[t for t in batch.get("targets", []) if t.get("reaction_id") in reactions | {None}])
    with TemporaryDirectory(prefix="uplc-raw-regression-") as tmp:
        work = Path(tmp)
        scripts = work / "scripts"
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        manifest, out = work / "batch.json", work / "result"
        manifest.write_text(json.dumps(subset, ensure_ascii=False), encoding="utf-8")
        started = monotonic()
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(scripts / "first_analysis.py"), str(manifest),
                              "--task", "candidate_comparison", "--prompt", "Compare candidate signals by condition.",
                              "--language", args.language, "--out", str(out)])
        elapsed = monotonic() - started
        if not (out / "scientific.json").is_file():
            raise ValueError(f"First analysis produced no scientific record (exit {run.returncode}).")
        science = json.loads((out / "scientific.json").read_text(encoding="utf-8"))
        receipt = json.loads((out / "run_receipt.json").read_text(encoding="utf-8"))
        if not receipt.get("raw_sources"):
            raise ValueError(f"No completed RAW reads: {science['limitations']}; {receipt.get('errors', [])}")
        if receipt["raw_sources"] != hashes or hashes != {i: acquisition_hash(p) for i, p in raw.items()}:
            raise ValueError("RAW source hashes differ before, during or after reading.")
        issues = validate_delivery(out, science)
        if issues:
            raise ValueError("Published tables or summary failed validation: " + "; ".join(issues))
        candidate = science["candidate_comparison"]
        summary = dict(candidate["summary"], observations=len(science["observations"]),
                       preferred_groups=sum(g["preferred_injection_id"] is not None for g in candidate["groups"]))
        print(json.dumps({"seconds": round(elapsed, 2), "status": science["status"], "summary": summary,
                          "pairs": [{"rt_min": g["rt_min"], "comparisons": g["comparisons"]} for g in candidate["groups"]
                                    if g["comparisons"]], "reports_verified": True}, indent=2, ensure_ascii=False))
        for key, value in args.expect:
            if key not in summary or summary[key] != int(value):
                raise ValueError(f"Expected {key}={value}, observed {summary.get(key)}.")
        if run.returncode or science["status"] != "complete":
            raise ValueError(f"Incomplete candidate regression (first-analysis exit {run.returncode}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Authorized raw-data folder or batch manifest")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--reaction", help="Reaction ID in the sample map")
    choice.add_argument("--injection", action="append", help="Explicit injection ID; repeat for multiple samples")
    parser.add_argument("--expect", nargs=2, action="append", default=[], metavar=("SUMMARY_FIELD", "COUNT"))
    parser.add_argument("--language", choices=("en", "zh"), default="en")
    verify(parser.parse_args())
