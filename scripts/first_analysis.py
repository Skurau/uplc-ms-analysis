"""Run an independent first analysis from the supplied request and batch sources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import sys
from tempfile import TemporaryDirectory
import unicodedata
from uuid import uuid4

from acquisition_channels import auto_functions
from batch_sources import load_batch, read_json
from check_inputs import inspect, TASK_QUESTION
from extract_features import extract, file_hash
from input_evidence import merge_evidence
from input_facts import fill_prompt_facts
from normalize_inputs import normalize_batch, semantic_inputs
from screen_targets import screen
from track_features import track
from waters_reader import read_raw


CONDITION_COMPARE = r"条件(?:筛选|比较|对比)|(?:比较|对比|筛选).{0,12}条件|峰.{0,5}条件|\bcompar(?:e|ing|ison of)\s+(?:\w+\s+){0,3}conditions?\b"
YIELD = r"收率|产率|\byields?\b"
PRODUCT_RESPONSE = r"产物.{0,12}(?:相对响应|响应比)|(?:相对响应|响应比).{0,8}产物|(?:relative responses?|response ratios?).{0,20}products?|products?.{0,20}(?:relative responses?|response ratios?)"
ADDITIVE_COMPARE = r"(?:哪种|不同|更换|比较|对比|筛选).{0,5}添加剂|添加剂.{0,8}(?:比较|筛选|较强)|\b(?:compare|which|different) additives?\b"
CANDIDATE_SIGNAL = r"\bcandidate_comparison\b|底物(?:适用)?范围|哪些底物|适用.{0,6}底物|候选(?:质量|峰|信号)|\b(?:substrate scope|candidate (?:peaks?|signals?))\b"
TASKS = {
    "known_target": r"\bknown_target\b|\bknown (?:targets?|products?)\b|已知(?:产物|目标)|目标产物|定量分析|" + YIELD + "|" + PRODUCT_RESPONSE,
    "feature_tracking": r"\bfeature_tracking\b|\btrack(?:ing)?\s+(?:\w+\s+){0,2}(?:peaks?|features?|byproducts?)\b|\bunknown (?:peaks?|features?|targets?)\b|\bby-?products?\b|未知峰|副产物|追踪|跟踪",
    "structure_hypothesis": r"\bstructure_hypothesis\b|\bstructur(?:e|al) hypothes[ie]s\b|\binfer(?:ring)?\s+(?:\w+\s+){0,2}structures?\b|推测.{0,5}结构|结构(?:推断|假说|推测)|推断.{0,5}结构",
    "candidate_comparison": CANDIDATE_SIGNAL + "|" + ADDITIVE_COMPARE,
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
    if "candidate_comparison" in named and "known_target" in named:
        # "Stronger target product signal" describes the candidate screen unless quantitation is also requested.
        if not re.search(r"定量|已知(?:目标|产物)|内标比|相对响应|响应比|known_target|quantif|quantitat|\bknown (?:target|product)|" + YIELD + "|" + PRODUCT_RESPONSE, request):
            named.remove("known_target")
    if "candidate_comparison" in named and not re.search(CANDIDATE_SIGNAL, request):
        if len(named) > 1 or not re.search(r"产物|候选|信号|离子|product|signal|ion\b", request):
            named.remove("candidate_comparison")
    if named:
        return named
    default = batch.get("task")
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


def record_digest(record):
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def machine_id():
    """Use a digest of the Windows installation ID only in the local run receipt."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            guid = winreg.QueryValueEx(key, "MachineGuid")[0]
    except OSError:
        return None
    return record_digest(["waters-workstation-v1", guid.strip().lower()]) if guid else None


def prepare_inputs(source, prompt, requested_tasks=None, evidence=None):
    original, root = load_batch(source)
    if any(not isinstance(row, dict) for row in original["samples"]):
        raise ValueError("Each samples entry must be a JSON object with an injection_id and sample_id")
    batch, conflicts = normalize_batch(original)
    filled, facts, disagreements = fill_prompt_facts(batch, prompt)
    if evidence is not None:
        filled, extra_facts, extra_conflicts = merge_evidence(filled, evidence, facts)
        facts.extend(extra_facts)
        disagreements.extend(extra_conflicts)
    batch, after = normalize_batch(filled)
    conflicts = conflicts + disagreements + [item for item in after if item not in conflicts]
    tasks = list(dict.fromkeys(requested_tasks)) if requested_tasks else resolve_tasks(prompt, batch)
    fields = semantic_inputs(batch, tasks)
    request, _ = request_text(prompt)
    reports = {task: inspect({**batch, "task": task}, root,
                             compare_conditions=bool(re.search(CONDITION_COMPARE + "|" + ADDITIVE_COMPARE, request)),
                             compare_additives=bool(re.search(ADDITIVE_COMPARE, request)),
                             automatic=True,
                             two_products=bool(re.search(r"(?:两|二|2)类产物|two (?:classes of )?products", request)))
               for task in tasks}
    requested_outputs = []
    if re.search(YIELD, request):
        requested_outputs.append({"scope": "batch", "item": "calibrated_yield", "action":
            "首次分析脚本只计算筛查响应。请提供与本批目标、内标和方法相容的独立实测校准，转入已校准的收率流程；若本次只需响应，请明确限定任务。"})
    from select_samples import selection_count
    selection, count = selection_count(prompt)
    if selection == "needs_count":
        requested_outputs.append({"scope": "batch", "item": "selection_count", "action": "需要推荐多少个不同样品做核磁？"})
    elif selection == "requested":
        tubes = {(s["plate_id"], s["well"]) if s.get("plate_id") and s.get("well") else (s.get("sample_id"),)
                 for s in batch["samples"] if s.get("role", "reaction") == "reaction" and s.get("sample_id")}
        if count > len(tubes):
            requested_outputs.append({"scope": "batch", "item": "selection_count", "action":
                f"请求选择 {count} 个样品，当前只有 {len(tubes)} 个不同反应样品。请核对样品清单或调整选样数量。"})
    missing = any(report["missing"] for report in reports.values())
    source_fields = ("injection_id", "sample_id", "sample_id_source", "data_file", "path", "profile",
                     "source_sheet", "source_row", "source_plate_cell", "role_source", "mapping_status")
    review = {"schema": "uplc-input-review-v1", "source": str(source), "prompt": prompt, "facts": facts,
              "source_workbook": batch.get("source_workbook"),
              "sample_sources": [{key: row[key] for key in source_fields if key in row} for row in batch["samples"]],
              "conflicts": conflicts, "preflight": reports, "requested_outputs": requested_outputs,
              "tasks": tasks, "fields": fields,
              "method_input_sha256": None if conflicts else record_digest(fields),
              "status": "needs_information" if conflicts or not tasks or missing or requested_outputs else "ready"}
    if review["status"] != "ready":
        questions = [] if tasks else [TASK_QUESTION]
        affected = {}
        for entry in [*conflicts, *requested_outputs, *(m for report in reports.values() for m in report["missing"])]:
            scope = entry.get("injection_id") or entry.get("reaction_id") or entry.get("scope", "batch")
            if isinstance(scope, dict):
                scope = json.dumps(scope, sort_keys=True, ensure_ascii=False)
            field = entry.get("field") or entry.get("item") or entry.get("reason")
            action = entry.get("action") or f"请核对 {field} 的冲突记录，确认采用值和来源。"
            affected.setdefault(action, {})[scope] = None
        for action, locations in affected.items():
            scopes = list(locations)
            prefix = "、".join(scopes[:3]) + (f" 等 {len(scopes)} 项" if len(scopes) > 3 else "")
            questions.append(action if scopes == ["batch"] else f"{prefix} · {action}")
        review["clarification"] = "\n".join(questions)
    return batch, root, review


def reusable_manifest(batch, root, destination):
    """Keep the saved manifest runnable when its files live outside the output directory."""
    manifest = deepcopy(batch)

    def relative(value):
        path = (root / value).resolve()
        try:
            return Path(os.path.relpath(path, destination)).as_posix()
        except ValueError:  # Windows paths on different drives
            return str(path)

    for row in manifest["samples"]:
        for key in ("data_file", "path", "profile"):
            if row.get(key):
                row[key] = relative(row[key])
    if manifest.get("source_workbook"):
        manifest["source_workbook"] = relative(manifest["source_workbook"])
    return manifest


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
        sample.update(path=str(header), format=fmt)
        if profile is not None:
            sample["profile"] = str(profile)
        else:
            sample.pop("profile", None)
    elif fmt == "dac":
        header = source
        profile = (root / sample["profile"]).resolve() if sample.get("profile") else None
    elif fmt == "trace_csv" or (fmt is None and source.suffix.lower() == ".csv"):
        sample["format"] = "trace_csv"
        return provenance, limits, reader
    else:
        raise ValueError(f"Unsupported input format for {sample['injection_id']}")
    scopes = []
    functions, limits = auto_functions(header, profile, batch, sample, search_scopes=scopes)
    if scopes:
        provenance["search_scopes"] = scopes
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
    return [{"role": sample.get("role", "reaction"), **{k: sample[k] for k in fields if k in sample}}
            for sample in samples]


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
        candidate = result.get("candidate_comparison", {})
        single_pairs = any(g["comparisons"] for g in candidate.get("single_polarity_groups", []))
        if not has_pairs and not candidate.get("summary", {}).get("comparable_groups") and not single_pairs:
            missing.append("The requested condition comparison has no pair with comparable measurements.")
    return missing


def analyze(source, prompt, temp, workers=1, requested_tasks=None, *, prepared_inputs=None):
    batch, root, review = prepared_inputs if prepared_inputs is not None else prepare_inputs(source, prompt, requested_tasks)
    batch = deepcopy(batch)
    tasks = review["tasks"]
    samples = batch["samples"]
    result = {"schema": "uplc-first-analysis-v1", "task": tasks, "status": "needs_information",
              "samples": scientific_samples(review["fields"]["samples"]), "inputs": [], "observations": [],
              "tracking": {}, "target_screen": {}, "selection": [], "limitations": []}
    receipt = {"prompt": prompt, "source": str(source), "source_workbook": batch.get("source_workbook"),
               "run_id": str(uuid4()), "machine_id": machine_id(), "raw_sources": {},
               "method_input_sha256": review["method_input_sha256"],
               "python": {"implementation": platform.python_implementation(), "version": platform.python_version()},
               "reader_dlls": {}, "engine_sha256": engine_hashes(),
               "sample_sources": [{k: v for k, v in s.items() if k in
                                   ("injection_id", "data_file", "path", "source_sheet", "source_row", "supplementary_conditions")} for s in samples]}
    reports = review["preflight"]
    receipt["preflight"] = reports
    if review["status"] != "ready":
        result.update(clarification=review["clarification"], limitations=[review["clarification"]])
        return result, receipt
    positive_request, _ = request_text(prompt)
    candidates = "candidate_comparison" in tasks
    if candidates:
        batch["_include_candidate_ions"] = True
    for s in samples:
        if not s.get("method_id"):
            s["method_id"] = "unverified:" + s["injection_id"]
            result["limitations"].append({"injection_id": s["injection_id"], "reason": "unverified_method"})
    def prepare(item):
        index, sample = item
        try:
            original = (root / (sample.get("path") or sample["data_file"])).resolve()
            from_raw = original.is_dir() and original.suffix.lower() == ".raw"
            data, warnings, reader = prepare_sample(index, sample, batch, root, temp)
            return data, warnings, reader, from_raw, None
        except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
            return None, [], None, False, str(error)

    prepared = []
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for sample, (data, warnings, reader, from_raw, error) in zip(samples, pool.map(prepare, enumerate(samples))):
            key = sample["injection_id"]
            if error is not None:
                errors.append({"injection_id": key, "reason": "source_read_failed"})
                receipt.setdefault("errors", []).append({"injection_id": key, "detail": error})
                continue
            result["inputs"].append({"injection_id": key, **data})
            if from_raw:
                receipt["raw_sources"][key] = data["source_sha256"]
            if reader:
                receipt["reader_dlls"][key] = reader
            if warnings:
                result["limitations"].append({"injection_id": key, "coverage": warnings})
            prepared.append(sample)
    result["limitations"].extend(errors)
    if errors or not prepared:
        result["clarification"] = "请核对读取失败的采集文件及对应的已核实数值导出。详情见 run_receipt.json。"
        return result, receipt
    working = {**batch, "samples": prepared}
    peaks = extract(working, root)
    receipt["software"] = peaks.pop("software")
    receipt["processing_inputs"] = [{k: v for k, v in s.items() if k not in
                                     {"path", "profile", "scan_metadata"}} for s in peaks.pop("inputs")]
    for failure in peaks["failures"]:
        failure.pop("path", None)
    if peaks["failures"]:
        result["failures"] = peaks["failures"]
        result["clarification"] = "进样读取或处理失败，请按 failures 中的进样编号和原因核对数值导出后重新运行。"
        return result, receipt
    result["observations"] = peaks["observations"]
    result["coverage"] = peaks["coverage"]
    result["failures"] = peaks["failures"] + peaks["channel_failures"]
    result["calibrations"] = peaks["calibrations"]
    result["associations"] = peaks["associations"]
    failures = result["failures"]
    if tasks == ["candidate_comparison"]:
        # A successfully read full scan can have zero points at a registered mass.
        failures = [f for f in failures if f.get("status") not in {"channel_not_sampled", "insufficient_points"}]
    partial = bool(errors or failures or any(r["missing"] for r in reports.values()))
    partial |= any(not scope["selected_mz"] for row in result["inputs"] for scope in row.get("search_scopes", []))
    if "known_target" in tasks:
        result["target_screen"] = screen(peaks, working)
        screens = result["target_screen"]["targets"]
        if not screens or any(t["status"] != "screened" for t in screens):
            partial = True
            result["limitations"].append("Target-specific responses require attributable analyte and internal-standard signals.")
        if re.search(r"(?:两|二|2)类产物|two (?:classes of )?products", positive_request) and len(
                {t["target_id"] for t in screens if t["status"] == "screened"}) < 2:
            partial = True
            result["limitations"].append("Two distinct product responses have not both been established.")
    if candidates:
        from candidate_comparison import compare_candidates
        unavailable = set(s["injection_id"] for s in samples) - set(s["injection_id"] for s in prepared)
        inputs = {**peaks, "failures": [*peaks["failures"], *({"injection_id": i} for i in sorted(unavailable))]}
        result["candidate_comparison"] = compare_candidates(inputs, batch)
        incomplete = {"ambiguous_target_masses", "missing_target_ions", "missing_target_channel", "read_failed", "unverified_method"}
        if result["candidate_comparison"]["status"] != "evaluated" or any(
                row["status"] in incomplete for row in result["candidate_comparison"]["samples"]):
            partial = True
    if set(tasks) & {"feature_tracking", "structure_hypothesis"}:
        tracked = track(working, peaks)
        tracked["search_scopes"] = [{"injection_id": row["injection_id"], **scope}
                                    for row in result["inputs"] for scope in row.get("search_scopes", [])]
        for key in ("task", "schema_version", "groups", "matrix", "comparisons", "parameters", "conditions",
                    "match_edges", "search_scopes"):
            result["tracking"][key] = tracked[key]
        result["tracking"]["observations"] = tracked["observations"]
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
    scripts = Path(__file__).resolve().parent
    hashes = {p.name: file_hash(p) for p in scripts.iterdir() if p.suffix in {".py", ".ps1"}}
    # The skill instructions and batch template also influence independent intake decisions.
    root = scripts.parent
    for path in [root / "SKILL.md", *sorted((root / "references").glob("*"))]:
        if path.is_file():
            hashes[path.relative_to(root).as_posix()] = file_hash(path)
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    request = parser.add_mutually_exclusive_group(required=True)
    request.add_argument("--prompt")
    request.add_argument("--prompt-file", type=Path)
    request.add_argument("--previous-round", type=Path, metavar="DIRECTORY",
                         help="Continue from the preceding input review")
    request.add_argument("--rerun", action="store_true",
                         help="Recalculate from a prior run's saved manifest, request and confirmed tasks")
    parser.add_argument("--out", type=Path, required=True, help="New run directory")
    parser.add_argument("--prepare-only", action="store_true",
                        help="Write the normalized input and preflight review without peak analysis")
    parser.add_argument("--evidence", type=Path, help="JSON list of additional facts with source and quote")
    parser.add_argument("--whole-workflow", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--answer-file", type=Path,
                        help="User's verbatim clarification for this round (UTF-8, with --previous-round)")
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 5))
    parser.add_argument("--task", choices=tuple(TASKS), action="append",
                        help="Run the stated task explicitly; repeat to request multiple tasks")
    parser.add_argument("--language", choices=("en", "zh"), help="Language of the generated reports")
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        if out.exists() or any(p.suffix.lower() in {".raw", ".d"} for p in (out, *out.parents)):
            raise ValueError("Use a new output directory outside RAW acquisitions")
        source = args.source.resolve()
        saved_hash = None
        history = None
        previous_evidence = None
        answer = None
        if args.previous_round or args.whole_workflow:
            from workflow_history import begin, combined_prompt, append_round, verify_sources
            if args.rerun or (args.answer_file and not args.previous_round):
                parser.error("Start an independent session with the original request; supply answers with --previous-round.")
            previous = read_json(args.previous_round / "workflow_history.json") if args.previous_round else None
            prompt = args.prompt_file.read_text(encoding="utf-8-sig") if args.prompt_file else args.prompt
            history = begin(args.source, out, prompt, machine_id(), engine_hashes(), previous=previous)
            if previous:
                last = previous["rounds"][-1]
                previous_evidence = last["evidence"]
                args.task = args.task or last["requested_tasks"]
            answer = args.answer_file.read_text(encoding="utf-8-sig") if args.answer_file else None
            prompt = combined_prompt(history, answer)
        elif args.answer_file:
            parser.error("--answer-file requires --previous-round.")
        elif args.rerun:
            if args.task or args.evidence or args.prepare_only:
                parser.error("--rerun uses the saved task and inputs. To revise them, supply the manifest and a new prompt.")
            previous = read_json(source / "input_review.json")
            receipt = read_json(source / "run_receipt.json")
            saved_hash = receipt.get("method_input_sha256")
            if "artifacts_sha256" in receipt:
                for name in ("batch.json", "input_review.json"):
                    if file_hash(source / name) != receipt["artifacts_sha256"].get(name):
                        raise ValueError(f"Prior run input changed: {name}. Supply a new request for revised inputs.")
            if (previous.get("status") != "ready" or not saved_hash or not previous.get("tasks")
                    or saved_hash != record_digest(previous["fields"])
                    or saved_hash != previous.get("method_input_sha256")
                    or previous.get("prompt") != receipt.get("prompt")
                    or previous.get("tasks") != receipt.get("tasks", previous["fields"].get("tasks"))):
                raise ValueError("Prior run lacks a consistent request and confirmed method inputs.")
            source = source / "batch.json"
            prompt, args.task = receipt["prompt"], previous["tasks"]
            args.language = args.language or receipt.get("language")
        else:
            prompt = args.prompt if args.prompt_file is None else args.prompt_file.read_text(encoding="utf-8-sig")
        batch = None
        evidence = previous_evidence
        try:
            evidence = read_json(args.evidence) if args.evidence else previous_evidence
            prepared = prepare_inputs(source, prompt, args.task, evidence)
            batch, root, review = prepared
            if history is not None:
                review["input_base_relative"] = root.resolve().relative_to(source).as_posix()
                review["source_inventory_paths"] = {
                    s["injection_id"]: (root / (s.get("path") or s["data_file"])).resolve().relative_to(source).as_posix()
                    for s in batch["samples"] if s.get("injection_id") and (s.get("path") or s.get("data_file"))
                }
        except (OSError, ValueError) as error:
            review = {"schema": "uplc-input-review-v1", "status": "needs_information", "source": str(source),
                      "prompt": prompt, "method_input_sha256": None, "conflicts": [], "tasks": [],
                      "source_issue": {"scope": "batch", "item": "input_source", "reason": type(error).__name__},
                      "clarification": f"请核对输入资料后重试。{error}"}
        if args.rerun and saved_hash != review["method_input_sha256"] and review["status"] == "ready":
            raise ValueError("Saved manifest method inputs changed. Supply a new request to analyze a revised batch.")
        if args.rerun and review["status"] == "ready":
            review["facts"] = previous.get("facts", [])
        run_analysis = review["status"] == "ready" and not args.prepare_only
        records = {"input_review.json": review}
        if history is not None:
            history = append_round(history, review, answer=answer, evidence=evidence, requested_tasks=args.task,
                                   prepare_only=args.prepare_only)
            records["workflow_history.json"] = history
        if batch is not None and not review["conflicts"]:
            manifest = reusable_manifest(batch, root, out)
            if len(review["tasks"]) == 1:
                manifest["task"] = review["tasks"][0]
            records["batch.json"] = manifest
        if run_analysis:
            with TemporaryDirectory() as work:
                result, receipt = analyze(source, prompt, Path(work), args.workers, args.task,
                                          prepared_inputs=prepared)
            chinese = re.search(r"中文(?:交付|报告|输出|结果|回复)|用(?:简体)?中文|"
                                r"in (?:simplified )?chinese", request_text(prompt)[0])
            language = args.language or ("zh" if chinese else "en")
            receipt.update(tasks=review["tasks"], language=language)
            if history is not None:
                receipt.update(workflow_session_id=history["session_id"],
                               workflow_round_id=history["rounds"][-1]["round_id"],
                               workflow_head_sha256=history["head_sha256"])
            receipt["scientific_sha256"] = record_digest(result)
            if receipt["engine_sha256"] != engine_hashes():
                raise ValueError("Skill files changed during analysis; run again with a stable version.")
            records["scientific.json"] = result
        out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=out.parent) as stage:
            bundle = Path(stage) / "run"
            bundle.mkdir()
            if run_analysis and (result["target_screen"] or
                                 (result["selection"] and result["selection"]["status"] != "not_requested")):
                from screening_report import screening_report
                (bundle / "target_screen.md").write_text(screening_report(result, language=language),
                                                         encoding="utf-8", newline="\n")
            if run_analysis and result["tracking"]:
                from check_delivery import tracking_report
                (bundle / "tracking_report.md").write_text(tracking_report(result["tracking"], language=language),
                                                            encoding="utf-8")
            if run_analysis and "candidate_comparison" in result:
                from candidate_delivery import validate_delivery, write_candidate_delivery
                write_candidate_delivery(bundle, result, language=language)
                issues = validate_delivery(bundle, result, language=language)
                if issues:
                    raise ValueError("Candidate delivery failed verification: " + " / ".join(issues))
            for name, data in records.items():
                with (bundle / name).open("w", encoding="utf-8", newline="\n") as stream:
                    if name in ("batch.json", "input_review.json"):
                        json.dump(data, stream, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
                    else:
                        json.dump(data, stream, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
                    stream.write("\n")
            if run_analysis:
                receipt["artifacts_sha256"] = {path.name: file_hash(path) for path in sorted(bundle.iterdir())}
                with (bundle / "run_receipt.json").open("x", encoding="utf-8", newline="\n") as stream:
                    json.dump(receipt, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
                    stream.write("\n")
            if history is not None:
                verify_sources(history, source)
                if history["engine_sha256"] != engine_hashes():
                    raise ValueError("The analysis program changed during this review or run.")
            bundle.rename(out)
        if not run_analysis:
            print(f"{review['status']}: see {out / 'input_review.json'}")
            if review.get("clarification"):
                print(review["clarification"])
            return 0 if review["status"] == "ready" else 2
        print(f"{result['status']}: {len(result['samples'])} injections, {len(result['observations'])} peak observations")
        if result.get("clarification"):
            print(result["clarification"])
        if args.rerun:
            from compare_runs import scientific_diff
            comparison = scientific_diff(source.parent, out)
            print(json.dumps(comparison, ensure_ascii=False))
            return comparison["exit_code"]
        return 0 if result["status"] == "complete" else 2
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
