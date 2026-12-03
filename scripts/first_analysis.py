"""Run an independent first analysis from the supplied request and batch sources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import platform
import re
import sys
from tempfile import TemporaryDirectory
import unicodedata

from acquisition_channels import auto_functions
from batch_sources import load_batch
from check_inputs import inspect
from extract_features import extract, file_hash
from screen_targets import screen
from track_features import track
from waters_reader import read_raw


CONDITION_COMPARE = r"条件(?:筛选|比较|对比)|(?:比较|对比|筛选).{0,12}条件|峰.{0,5}条件|\bcompar(?:e|ing|ison of)\s+(?:\w+\s+){0,3}conditions?\b"
YIELD = r"收率|产率|\byields?\b"
TASKS = {
    "known_target": r"\bknown_target\b|\bknown (?:targets?|products?)\b|已知(?:产物|目标)|目标产物|定量分析|" + YIELD,
    "feature_tracking": r"\bfeature_tracking\b|\btrack(?:ing)?\s+(?:\w+\s+){0,2}(?:peaks?|features?|byproducts?)\b|\bunknown (?:peaks?|features?|targets?)\b|\bby-?products?\b|未知峰|副产物|追踪|跟踪",
    "structure_hypothesis": r"\bstructure_hypothesis\b|\bstructur(?:e|al) hypothes[ie]s\b|\binfer(?:ring)?\s+(?:\w+\s+){0,2}structures?\b|推测.{0,5}结构|结构(?:推断|假说|推测)|推断.{0,5}结构",
}


def request_text(prompt):
    request = unicodedata.normalize("NFKC", prompt).casefold()
    request = re.sub(r'["“][^"”]*[\\/][^"”]*["”]|\]\([^)]*\)', ' ', request)
    request = re.sub(r"\bnot only\b|不仅|不只", " ", request)
    only = list(re.finditer(r"(?:这次|此次|本次|现在|actually|this time)[,， ]*(?:只(?:要|需)?|仅(?:需)?|only)\s*", request))
    if only:
        request = request[only[-1].end():]
    negative = r"(?:不要|不用|无需|别做|不做|不必|不分析|不要求|不需要|不计算|不比较|不追踪|不推断|不报告|排除|跳过|\b(?:do not|don't|skip|exclude|without|not|no)\b)"
    affirm, exclude = [], []
    for clause in re.split(r"[,;。.!?\n]|\b(?:but|instead)\b|但(?:是)?|而是|(?=仅(?:需|做|追踪|分析)|只(?:需|做|追踪|分析|比较))", request):
        match = re.search(negative, clause)
        affirm.append(clause[:match.start()] if match else clause)
        if match:
            exclude.append(clause[match.start():])
    return "\n".join(affirm), "\n".join(exclude)


def resolve_tasks(prompt, batch):
    """Use the same literal request on every host. Never manufacture a batch task."""
    request, excluded = request_text(prompt)
    named = [task for task, pattern in TASKS.items() if re.search(pattern, request)]
    if batch.get("task") and batch["task"] not in TASKS:
        raise ValueError("Invalid task in source manifest")
    if named:
        return named
    default = batch.get("task")
    if not default and (batch.get("reference_targets") or any(r.get("product") for r in batch.get("reactions", {}).values())):
        default = "known_target"
    if re.search(CONDITION_COMPARE, request) and not default:
        default = "feature_tracking"
    return [default] if default and not re.search(TASKS[default], excluded) else []


def acquisition_hash(path):
    if path.is_file():
        return file_hash(path)
    files = sorted((p.relative_to(path).as_posix(), p) for p in path.rglob("*") if p.is_file())
    if not files:
        raise ValueError(f"Empty acquisition: {path.name}")
    digest = hashlib.sha256()
    for name, member in files:
        digest.update(name.encode("utf-8") + b"\0" + bytes.fromhex(file_hash(member)))
    return digest.hexdigest()


def prepare_sample(index, sample, batch, root, temp):
    source = (root / (sample.get("path") or sample["data_file"])).resolve()
    fmt = sample.get("format", batch.get("format"))
    provenance = {"source_sha256": acquisition_hash(source)}
    limits = []
    reader = None
    if source.is_dir() or fmt in {"raw", "waters_raw"}:
        header, profile = read_raw(source, temp / f"raw-{index}")
        reader = json.loads(header.read_text(encoding="utf-8-sig")).get("reader_dlls")
        fmt = "dac"
        sample.update(path=str(header), profile=str(profile), format=fmt)
    elif fmt == "dac":
        header = source
        profile = (root / sample["profile"]).resolve() if sample.get("profile") else None
    elif fmt == "trace_csv" or (fmt is None and source.suffix.lower() == ".csv"):
        sample["format"] = "trace_csv"
        return provenance, limits, reader
    else:
        raise ValueError(f"Unsupported input format for {sample['injection_id']}")
    functions, limits = auto_functions(header, profile, batch, sample)
    sample["functions"] = functions
    provenance["functions"] = functions
    if profile:
        provenance["scan_sha256"] = file_hash(profile)
        flags = profile.with_suffix(profile.suffix + ".csv")
        if flags.is_file():
            provenance["scan_metadata_sha256"] = file_hash(flags)
    return provenance, limits, reader


def scientific_samples(samples):
    fields = ("injection_id", "sample_id", "role", "plate_id", "well", "method_id",
              "reaction_id", "conditions", "substrate_id")
    return [{k: sample[k] for k in fields if k in sample} for sample in samples]


def unmet_outputs(request, result, prepared):
    missing = []
    if re.search(YIELD, request):
        # This first-analysis engine produces screening responses, not calibrated yields.
        missing.append("Requested yield requires a compatible independent calibration and a calibrated yield result.")
    if any(str(s.get("method_id", "")).startswith("unverified:") for s in prepared):
        missing.append("Acquisition methods remain unverified for one or more injections.")
    if not any(c.get("status") == "acquired" for c in result.get("coverage", [])):
        missing.append("No verified channel coverage supports the requested analysis.")
    if re.search(CONDITION_COMPARE, request):
        targets = result["target_screen"].get("targets", [])
        has_pairs = any(t.get("pairs") for t in targets) or result["tracking"].get("comparisons")
        if not has_pairs:
            missing.append("The requested condition comparison has no pair with comparable measurements.")
    return missing


def analyze(source, prompt, temp, workers=1):
    batch, root = load_batch(source)
    batch = deepcopy(batch)
    tasks = resolve_tasks(prompt, batch)
    samples = sorted(batch["samples"], key=lambda s: s["injection_id"])
    batch["samples"] = samples
    result = {"schema": "uplc-first-analysis-v1", "task": tasks, "status": "needs_information",
              "samples": scientific_samples(samples), "inputs": [], "observations": [],
              "tracking": {}, "target_screen": {}, "selection": [], "limitations": []}
    receipt = {"prompt": prompt, "source": str(source), "source_workbook": batch.get("source_workbook"),
               "python": {"implementation": platform.python_implementation(), "version": platform.python_version()},
               "reader_dlls": {}, "engine_sha256": engine_hashes(),
               "sample_sources": [{k: v for k, v in s.items() if k in
                                   ("injection_id", "data_file", "path", "source_sheet", "source_row", "supplementary_conditions")} for s in samples]}
    if not tasks:
        result["limitations"].append("Specify known targets, feature tracking or structure hypotheses.")
        return result, receipt
    reports = {t: inspect({**batch, "task": t}, root) for t in tasks}
    receipt["preflight"] = reports
    eligible = set()
    for task, report in reports.items():
        if report["missing"]:
            result["limitations"].append({"task": task, "missing": report["missing"]})
        if task == "known_target":
            if not report["missing"]:
                eligible.update(s["injection_id"] for s in samples)
        else:
            eligible.update(report["eligible_injections"])
    if not eligible:
        return result, receipt
    active = [s for s in samples if s["injection_id"] in eligible]
    for s in active:
        if not s.get("method_id"):
            s["method_id"] = "unverified:" + s["injection_id"]
            result["limitations"].append({"injection_id": s["injection_id"], "reason": "unverified_method"})
    def prepare(item):
        index, sample = item
        try:
            data, warnings, reader = prepare_sample(index, sample, batch, root, temp)
            return data, warnings, reader, None
        except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
            return None, [], None, str(error)

    prepared = []
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for sample, (data, warnings, reader, error) in zip(active, pool.map(prepare, enumerate(active))):
            key = sample["injection_id"]
            if error is not None:
                errors.append({"injection_id": key, "reason": "source_read_failed"})
                receipt.setdefault("errors", []).append({"injection_id": key, "detail": error})
                continue
            result["inputs"].append({"injection_id": key, **data})
            if reader:
                receipt["reader_dlls"][key] = reader
            if warnings:
                result["limitations"].append({"injection_id": key, "coverage": warnings})
            prepared.append(sample)
    result["limitations"].extend(errors)
    if not prepared or (errors and tasks == ["known_target"]):
        return result, receipt
    working = {**batch, "samples": prepared}
    peaks = extract(working, root)
    receipt["software"] = peaks.pop("software")
    receipt["processing_inputs"] = [{k: v for k, v in s.items() if k not in
                                     {"path", "profile", "scan_metadata"}} for s in peaks.pop("inputs")]
    for failure in peaks["failures"]:
        failure.pop("path", None)
    result["observations"] = peaks["observations"]
    result["coverage"] = peaks["coverage"]
    result["failures"] = peaks["failures"] + peaks["channel_failures"]
    result["calibrations"] = peaks["calibrations"]
    result["associations"] = peaks["associations"]
    partial = bool(errors or result["failures"] or any(r["missing"] for r in reports.values()))
    positive_request, _ = request_text(prompt)
    requested_responses = bool(re.search(r"产物.{0,12}(?:相对响应|响应比)|(?:relative responses?|response ratios?).{0,20}products?", positive_request))
    may_screen = "known_target" not in tasks or not reports["known_target"]["missing"]
    if may_screen and ("known_target" in tasks or requested_responses):
        result["target_screen"] = screen(peaks, working)
        screens = result["target_screen"]["targets"]
        if not screens or any(t["status"] != "screened" for t in screens):
            partial = True
            result["limitations"].append("Target-specific responses require attributable analyte and internal-standard signals.")
        if re.search(r"(?:两|二|2)类产物|two (?:classes of )?products", positive_request) and len(
                {t["target_id"] for t in screens if t["status"] == "screened"}) < 2:
            partial = True
            result["limitations"].append("Two distinct product responses have not both been established.")
    if set(tasks) & {"feature_tracking", "structure_hypothesis"}:
        tracked = track(working, peaks)
        for key in ("groups", "matrix", "comparisons", "parameters", "conditions", "match_edges"):
            result["tracking"][key] = tracked[key]
    if "structure_hypothesis" in tasks:
        partial = True
        result["limitations"].append("Structure hypotheses require separately documented chemical evidence and review.")
    from select_samples import select_samples
    result["selection"] = select_samples(prompt, working, result["target_screen"])
    if result["selection"]["status"] != "not_requested":
        partial |= (result["selection"]["status"] != "selected" or
                    result["selection"]["basis"] == "condition_design_only")
    missing = unmet_outputs(positive_request, result, prepared)
    result["limitations"].extend(missing)
    result["status"] = "partial" if partial or missing else "complete"
    return result, receipt


def engine_hashes():
    return {p.name: file_hash(p) for p in Path(__file__).parent.iterdir() if p.suffix in {".py", ".ps1"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    request = parser.add_mutually_exclusive_group(required=True)
    request.add_argument("--prompt")
    request.add_argument("--prompt-file", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="New run directory")
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 5))
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        if out.exists() or any(p.suffix.lower() == ".raw" for p in (out, *out.parents)):
            raise ValueError("Use a new output directory outside RAW acquisitions")
        prompt = args.prompt if args.prompt_file is None else args.prompt_file.read_text(encoding="utf-8-sig")
        if not prompt.strip():
            raise ValueError("Supply the original request")
        with TemporaryDirectory() as work:
            result, receipt = analyze(args.source.resolve(), prompt, Path(work), args.workers)
        if receipt["engine_sha256"] != engine_hashes():
            raise ValueError("Skill files changed during analysis; run again with a stable version.")
        out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=out.parent) as stage:
            bundle = Path(stage) / "run"
            bundle.mkdir()
            for name, data in (("scientific.json", result), ("run_receipt.json", receipt)):
                with (bundle / name).open("w", encoding="utf-8", newline="\n") as stream:
                    json.dump(data, stream, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
                    stream.write("\n")
            bundle.rename(out)
        print(f"{result['status']}: {len(result['samples'])} injections, {len(result['observations'])} peak observations")
        return 0 if result["status"] == "complete" else 2
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
