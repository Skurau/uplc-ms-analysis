"""Check compact or four-file UPLC-MS deliveries and discovery reports without saving them."""

import argparse
from datetime import date, datetime, time
import json
from pathlib import Path
import re
from math import isfinite
from zipfile import BadZipFile

from compact_delivery import compact_files, inspect_compact, manifest_issues
from delivery_language import COLUMN_LABELS, check_pdf_language, label
from review_discovery import read_json, rows, tracking_records, verify_review, write_new


FILE_NAMES = {
    "01": ("Template_Results", ".xlsx"),
    "02": ("Sample_Evidence", ".pdf"),
    "03": ("Plate_Summary", ".pdf"),
    "04": ("Client_Summary", ".xlsx"),
}
REQUIRED = (
    "Name", "Source_ID", "Role", "Primary_IS", "P_RT_min", "P_Area", "IS_RT_min",
    "IS_Area", "Response", "Relative_Yield", "Yield", "Response_Status",
    "Review_Status", "Quant_Validity", "Evidence_Page",
)
NUMBER_FORMATS = {
    "P_RT_min": "0.00",
    "P_Area": "0.00",
    "IS_RT_min": "0.00",
    "IS_Area": "0.00",
    "Response": "0.0000",
    "Relative_Yield": "0.0%",
    "Yield": "0.0%",
    "Injection_Volume_uL": "0.000",
    "Quant_Wavelength_nm": "0",
}


def full_candidates(directory, number, label, extension):
    return [p for p in directory.glob(f"*_{number}_{label}_*{extension}")
            if p.is_file() and not p.name.startswith("~$")]


def find_deliverables(directory):
    files = {}
    project_releases = set()
    for number, (label, extension) in FILE_NAMES.items():
        candidates = full_candidates(directory, number, label, extension)
        if len(candidates) != 1:
            raise ValueError(f"Expected one {number}_{label} file, found {len(candidates)}")
        file = candidates[0]
        match = re.fullmatch(rf"([A-Za-z0-9_.-]+)_{number}_{label}_([A-Za-z0-9_.-]+)", file.stem)
        if not match:
            raise ValueError(f"Filename must contain an ASCII project and release: {file.name}")
        files[number] = file
        project_releases.add(match.groups())
    if len(project_releases) != 1:
        raise ValueError("Project and release in the four filenames must match.")
    return files


def inspect_summary(path, evidence_pages, issues, manifest=None, language=None):
    from openpyxl import load_workbook

    book = load_workbook(path, data_only=False)
    try:
        header_language = language
        if header_language is None:
            header_language = "zh" if book.sheetnames[:1] == [label("Results", "zh")] else "en"
        sheet_names = [label(key, header_language) for key in ("Results", "Dictionary")]
        if book.sheetnames != sheet_names:
            issues.append(f"04: expected {', '.join(sheet_names)} in that order.")
            return 0
        for sheet in book:
            if sheet.freeze_panes != "A2":
                issues.append(f"04 {sheet.title}: expected only the first row frozen at A2.")
            off_center = [
                cell.coordinate
                for row in sheet.iter_rows()
                for cell in row
                if cell.value is not None
                and (cell.alignment.horizontal != "center" or cell.alignment.vertical != "center")
            ]
            if off_center:
                examples = ", ".join(off_center[:5])
                issues.append(
                    f"04 {sheet.title}: {len(off_center)} nonempty cells must be "
                    f"centered horizontally and vertically (e.g. {examples})."
                )
        results = book[sheet_names[0]]
        if len(results.tables) != 1 or results.auto_filter.ref:
            issues.append("04 Results: expected one Excel table and no overlapping sheet AutoFilter.")
        date_fields = {"Acq_Date": (date, datetime), "Acq_Time": (time,)}
        headers = {label(field, header_language): field for field in COLUMN_LABELS}
        other_headers = {}
        if language is not None:
            other_language = "en" if language == "zh" else "zh"
            other_headers = {label(field, other_language): field for field in COLUMN_LABELS}
        columns = {}
        for cell in results[1]:
            header = cell.value
            if isinstance(header, str) and header:
                key = headers.get(header, header)
                if header in other_headers and header not in headers:
                    field = other_headers[header]
                    issues.append(f"04 Results: expected header {label(field, language)} in place of {header}.")
                if key in columns:
                    issues.append(f"04 Results: duplicate header {header}.")
                columns[key] = cell.column
        if any(key.casefold() == "quan_trace" for key in columns):
            issues.append("04 Results: Quan_Trace must be absent.")
        for field in REQUIRED:
            if field not in columns:
                issues.append(f"04 Results: missing field {label(field, header_language)}.")
            elif results.column_dimensions[results.cell(1, columns[field]).column_letter].hidden:
                issues.append(f"04 Results: required field {field} is hidden.")
        seen_sources = set()
        last_page = 0
        count = 0
        for row in results.iter_rows(min_row=2):
            if all(cell.value is None for cell in row):
                continue
            count += 1
            row_no = row[0].row
            if "Source_ID" in columns:
                id_value = row[columns["Source_ID"] - 1].value
                if not isinstance(id_value, str) or not id_value.strip() or id_value in seen_sources:
                    issues.append(f"04 row {row_no}: Source_ID must be nonempty and unique.")
                else:
                    seen_sources.add(id_value)
            if "Evidence_Page" in columns:
                page = row[columns["Evidence_Page"] - 1].value
                if type(page) is not int or not (last_page < page <= evidence_pages):
                    issues.append(f"04 row {row_no}: Evidence_Page must increase within the physical 02 pages.")
                else:
                    last_page = page
            for field, expected in NUMBER_FORMATS.items():
                if field not in columns:
                    continue
                cell = row[columns[field] - 1]
                if cell.value is not None and (
                    cell.data_type != "n" or cell.number_format != expected
                ):
                    issues.append(f"04 row {row_no}: {field} requires a numeric cell displayed as {expected}.")
            for field, types in date_fields.items():
                if field in columns:
                    cell = row[columns[field] - 1]
                    if cell.value is not None and not isinstance(cell.value, types):
                        issues.append(f"04 row {row_no}: {field} must use the Excel date/time type.")
        if not count:
            issues.append("04 Results: no sample records.")
        issues.extend(manifest_issues(manifest, seen_sources))
        return count
    finally:
        book.close()


def inspect(directory, profile=None, manifest=None, *, compare_conditions=False, language=None, scientific=None):
    from openpyxl import load_workbook
    from pypdf import PdfReader

    if scientific is not None and profile is None and not any(compact_files(directory)):
        from candidate_delivery import BOOK_NAME, SUMMARY_NAME, validate_delivery
        record = read_json(scientific)
        issues = validate_delivery(directory, record, language=language)
        sources = {s["injection_id"] for s in record["candidate_comparison"]["samples"]}
        issues.extend(manifest_issues(manifest, sources))
        return {"profile": "candidate", "checked_files": [BOOK_NAME, SUMMARY_NAME], "issues": issues,
                "result_records": len(sources), "manual_checks": ["Chromatogram interpretation and peak identity"]}
    if profile is None:
        compact = any(compact_files(directory))
        full = any(full_candidates(directory, num, label, ext) for num, (label, ext) in FILE_NAMES.items())
        if compact and full:
            raise ValueError("Both compact and full filenames are present. Select --profile compact or --profile full.")
        profile = "full" if full else "compact"
    if profile == "compact":
        return inspect_compact(directory, manifest, compare_conditions=compare_conditions, language=language,
                               scientific=read_json(scientific) if scientific is not None else None)
    if profile != "full":
        raise ValueError(f"Unknown delivery profile: {profile}")
    if compare_conditions:
        raise ValueError("--compare-conditions requires the compact profile.")
    if scientific is not None:
        raise ValueError("--scientific applies to candidate reports or a compact candidate delivery.")
    files = find_deliverables(directory)
    issues = []
    template = load_workbook(files["01"], data_only=False)
    try:
        for sheet in template:
            if getattr(sheet, "freeze_panes", None):
                view = sheet.sheet_view.pane
                if view is None or view.state in {"frozen", "frozenSplit"}:
                    issues.append(f"01 {sheet.title}: remove frozen rows and columns.")
    finally:
        template.close()

    page_counts = {}
    for number in ("02", "03"):
        with files[number].open("rb") as stream:
            report = PdfReader(stream)
            page_counts[number] = len(report.pages)
            if not page_counts[number]:
                issues.append(f"{number}: no PDF pages.")
            if not report.outline:
                issues.append(f"{number}: missing PDF bookmarks.")
            if language is not None:
                check_pdf_language(report, language, issues, files[number].name)
    records = inspect_summary(files["04"], page_counts["02"], issues, manifest, language)
    return {
        "profile": "full",
        "checked_files": [file.name for file in files.values()],
        "result_records": records,
        "pdf_pages": page_counts,
        "issues": issues,
        "manual_checks": [
            "Native Excel read-only open, object and historical formula preservation",
            "Horizontal and vertical alignment of cells written to 01 for this analysis",
            "PDF readability, plot layout, and actual navigation targets",
            "Source identity, cross-file scientific values, scope, and reproducibility",
        ],
    }


def tracking_report(data, withheld=(), *, language="en"):
    from discovery_terms import report_term
    from mass_scope import scope_heading

    if language not in ("en", "zh", "legacy-zh"):
        raise ValueError(f"Unsupported report language: {language}")
    en = language == "en"
    groups, observations = tracking_records(data)
    matrix = {}
    for cell in rows(data, "matrix"):
        gid, injection = cell["group_id"], cell["injection_id"]
        key = (gid, injection)
        if gid not in groups or not injection or key in matrix:
            raise ValueError(f"Invalid or duplicate matrix cell {key}.")
        oid = cell.get("observation_id")
        if oid is not None and (oid not in observations or observations[oid].get("group_id") != gid
                                or observations[oid]["injection_id"] != injection):
            raise ValueError(f"{key}: inconsistent matrix observation.")
        value = cell["response"]
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value)):
            raise ValueError(f"{key}: invalid response.")
        if value is not None:
            obs = observations.get(oid, {})
            basis = cell.get("response_basis")
            if (cell["status"] != "detected" or obs.get("status") != "detected"
                    or obs.get("match_status") == "ambiguous"
                    or obs.get("area_status") in {"unquantifiable", "unresolved_region_area"}
                    or basis not in {"raw_area", "internal_standard_ratio"}):
                raise ValueError(f"{key}: invalid observation or basis for quantitative response.")
            if basis == "raw_area" and value != obs.get("area"):
                raise ValueError(f"{key}: response disagrees with integrated area.")
            if basis == "internal_standard_ratio":
                standard = observations.get(cell.get("normalizer_observation_id"), {})
                area = standard.get("area")
                if (standard.get("injection_id") != injection or standard.get("status") != "detected"
                        or standard.get("area_status") in {"unquantifiable", "unresolved_region_area"}
                        or not area or area <= 0 or value != obs["area"] / area):
                    raise ValueError(f"{key}: response disagrees with standard or integrated areas.")
        matrix[key] = cell
    for gid, group in groups.items():
        for oid in group["observation_ids"]:
            key = (gid, observations[oid]["injection_id"])
            if key not in matrix or matrix[key].get("observation_id") != oid:
                raise ValueError(f"{key}: missing matrix record.")
    if set(matrix) != {(gid, inj) for gid in groups for inj in data["conditions"]}:
        raise ValueError("Matrix must cover every group and injection in conditions.")
    lines = (["# Byproduct feature tracking", "", f"Feature groups: {len(groups)}. Observations: {len(observations)}.",
              "", "## Condition comparisons", "", "Changes are reported from the left injection to the right. "
              "Each row identifies its response basis.", ""] if en else
             ["# 副产物特征追踪", "", f"特征组 {len(groups)}，观测 {len(observations)}。",
              "", "## 条件比较", "", "变化方向沿左侧进样到右侧进样。响应基准见各行。", ""])
    heading = scope_heading(data.get("search_scopes", []), language)
    if heading:
        lines[0] += " · " + heading
    if withheld:
        lines += [("Identification feedback requires regrouping. Comparisons on hold for " + ", ".join(withheld) + ".")
                  if en else "鉴定反馈要求重新归组，以下特征暂停条件比较：" + "、".join(withheld) + "。", ""]
    shown = 0
    for comparison in rows(data, "comparisons"):
        gid = comparison["group_id"]
        variable = comparison["variable"]
        factors = []
        for side in ("left", "right"):
            key = (gid, comparison[f"{side}_injection_id"])
            if key not in matrix or any(comparison[f"{side}_{field}"] != matrix[key][field]
                                        for field in ("response", "observation_id")):
                raise ValueError(f"{key}: comparison disagrees with matrix.")
            oid = matrix[key]["observation_id"]
            if observations.get(oid, {}).get("role") != "reaction" or comparison["response_basis"] != matrix[key]["response_basis"]:
                raise ValueError(f"{key}: condition comparison requires reaction observations with the same response basis.")
            conditions = data["conditions"][key[1]]
            if variable not in conditions or comparison[f"{side}_value"] != conditions[variable]:
                raise ValueError(f"{key}: reported variable or level disagrees with recorded conditions.")
            factors.append(conditions)
        if (factors[0].keys() != factors[1].keys() or
                {k for k in factors[0] if factors[0][k] != factors[1][k]} != {variable}):
            raise ValueError(f"{gid}: condition pair must differ in a single recorded variable.")
        left, right = comparison["left_response"], comparison["right_response"]
        if (left is None or right is None or left <= 0 or comparison["difference"] != right - left
                or comparison["ratio"] != right / left or comparison["direction"] !=
                ("increase" if right > left else "decrease" if right < left else "equal")):
            raise ValueError(f"{gid}: inconsistent trend direction or magnitude.")
        if gid in withheld:
            continue
        shown += 1
        direction = report_term(comparison["direction"], language)
        basis = report_term(comparison["response_basis"], language)
        status = report_term(comparison["comparison_status"], language)
        limitations = ", ".join(report_term(item, language) for item in comparison["limitations"])
        lines.append(f"- {gid} · {comparison['variable']} {comparison['left_value']} → {comparison['right_value']} · "
                     f"{comparison['left_injection_id']} → "
                     f"{comparison['right_injection_id']} · {comparison['left_response']} → "
                     f"{comparison['right_response']} · {direction} · {basis} · {status} · "
                     f"{limitations or ('no recorded limitations' if en else '无已记录限制')}")
    if not shown:
        lines.append("No records met the comparison criteria." if en else "无满足比较条件的记录。")
    lines += ["", "## Features and injections" if en else "## 特征与进样", ""]
    for group in groups.values():
        lines.append(f"- {group['group_id']} · {group['method_id']} / {group['channel_id']} · "
                     f"RT {group['rt_min']} min · {'observations' if en else '观测'} {', '.join(group['observation_ids'])}")
    if not groups:
        lines.append("No features were grouped." if en else "无已归组特征。")
    lines += ["", "## Responses and status" if en else "## 响应与状态", ""]
    for (gid, inj), cell in matrix.items():
        response = cell["response"] if cell["response"] is not None else "—"
        lines.append(f"- {gid} · {inj} · {report_term(cell['status'], language)} · {response} · "
                     f"{report_term(cell['response_basis'], language) or '—'}")
    return "\n".join(lines) + "\n"


def structure_report(review, tracking, *, language="en"):
    from discovery_terms import report_term

    current = verify_review(review, tracking)
    tracking_report(tracking, current["withhold_comparison_groups"], language=language)
    en = language == "en"
    features = {f["group_id"]: f for f in current["assessment"]["features"]}
    lines = (["# Structural hypotheses and isolation priorities", "", f"Revision {current['revision']}. "
              f"{current['assessment']['reason']}", ""] if en else
             ["# 未知峰结构假说与分离顺序", "", f"第 {current['revision']} 版。{current['assessment']['reason']}", ""])
    for item in current["queue"]:
        gid = item["group_id"]
        feature = features[gid]
        action = report_term(item["action"], "en" if en else "zh")
        pending = "pending" if en else "待选"
        injection, observation = item["selected_injection_id"] or pending, item["selected_observation_id"] or pending
        novelty = report_term(item["expected_novelty"], language)
        lines += [f"## {gid} · {action}", ""]
        if en:
            lines += [f"Selected injection: {injection} (observation {observation}). {feature['sample_reason']}",
                      "", f"Expected novelty: {novelty}. {feature.get('novelty_reason', 'Not yet assessed.')}",
                      "", f"Reaction source: {feature['reaction_source']}. Spectrum source: {feature['spectrum_source']}.",
                      "", f"Literature review: {feature['literature_review']}", "", f"Next step: {feature['next_action']}", ""]
        else:
            lines += [f"选样 {injection}（观测 {observation}）。{feature['sample_reason']}",
                      "", f"预期新颖性 {novelty}。{feature.get('novelty_reason', '尚未评估。')}",
                      "", f"反应来源 {feature['reaction_source']}。谱图来源 {feature['spectrum_source']}。",
                      "", f"文献核查 {feature['literature_review']}", "", f"下一步 {feature['next_action']}", ""]
        candidate_info = {candidate["candidate_id"]: candidate for candidate in feature["candidates"]}
        for result in item["candidates"]:
            candidate = candidate_info[result["candidate_id"]]
            lines += [f"- {candidate['candidate_id']} · {report_term(result['status_in_selected_sample'], language)} · "
                      f"{candidate['structure_or_class']} · {candidate['reaction_basis']}",
                      f"  {'Discriminating test:' if en else '区分实验'} {candidate['next_test']}"]
            for ev in candidate["evidence"]:
                source = f" ({ev['source']})" if en else f"（{ev['source']}）"
                lines.append(f"  - {report_term(ev['direction'], language)} · {report_term(ev['kind'], language)} · "
                             f"{ev['finding']}{source}")
            for ev in result["feedback_by_observation"]:
                source = f" ({ev['source']})" if en else f"（{ev['source']}）"
                lines.append(f"  - {'Identification feedback' if en else '鉴定反馈'} {ev['observation_id']} · "
                             f"{report_term(ev['outcome'], language)} · {ev['finding']}{source}")
        if not feature["candidates"]:
            lines.append("The feature is recorded. Current evidence does not support a testable structural candidate."
                         if en else "当前证据只支持保存特征，尚无可检验的结构候选。")
        lines.append("")
    if current["withhold_comparison_groups"]:
        lines += ["## Condition comparisons pending recalculation" if en else "## 等待重新计算的条件比较",
                  "", (", " if en else "、").join(current["withhold_comparison_groups"]), ""]
    if current["unreviewed_groups"]:
        lines += ["## Features outside this review" if en else "## 本轮未选特征", "",
                  (", " if en else "、").join(current["unreviewed_groups"]), ""]
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--task", choices=("known_target", "feature_tracking", "structure_hypothesis"),
                        default="known_target")
    parser.add_argument("--profile", choices=("compact", "full"), help="Known-target delivery profile (default: infer from files)")
    parser.add_argument("--language", choices=("en", "zh"),
                        help="Report language. New reports default to English; omit to replay older deliveries.")
    parser.add_argument("--manifest", type=Path, help="Check Results sources against the batch manifest injection IDs")
    parser.add_argument("--scientific", type=Path,
                        help="Replay the candidate workbook and conclusions against the first-analysis scientific JSON")
    parser.add_argument("--compare-conditions", action="store_true",
                        help="Require the Conditions sheet and single-condition detection section in a compact report")
    parser.add_argument("--tracking", type=Path, help="Tracking JSON used for a structure review")
    parser.add_argument("--review", type=Path, help="Apply identification feedback to a tracking report")
    parser.add_argument("--write-report", type=Path, help="Create a new discovery Markdown report")
    parser.add_argument("--report", type=Path, help="Verify a previously generated discovery report")
    args = parser.parse_args()
    try:
        if args.task == "known_target":
            if args.tracking or args.review or args.write_report or args.report:
                parser.error("Discovery report options require a discovery task.")
            from openpyxl.utils.exceptions import InvalidFileException
            from pypdf.errors import PdfReadError
            try:
                report = inspect(args.directory, args.profile, args.manifest,
                                 compare_conditions=args.compare_conditions, language=args.language, scientific=args.scientific)
            except (BadZipFile, InvalidFileException, PdfReadError) as exc:
                parser.exit(2, f"{exc}\n")
        else:
            if args.profile or args.manifest or args.compare_conditions or args.scientific:
                parser.error("--profile, --manifest, --scientific and --compare-conditions apply to known-target deliveries.")
            data = read_json(args.directory)
            if args.task == "structure_hypothesis":
                if not args.tracking:
                    parser.error("--tracking is required to replay a structure review.")
                if args.review:
                    parser.error("--review applies to feature-tracking reports.")
                tracking = read_json(args.tracking)

                def render(language):
                    return structure_report(data, tracking, language=language)
            else:
                if args.tracking:
                    parser.error("--tracking is used only for a structure review.")
                withheld = verify_review(read_json(args.review), data)["withhold_comparison_groups"] if args.review else []

                def render(language):
                    return tracking_report(data, withheld, language=language)

            content = render(args.language or "en")
            if args.report:
                existing = args.report.read_text(encoding="utf-8-sig")
                if existing != content and (args.language or not any(
                        existing == render(lang) for lang in ("zh", "legacy-zh"))):
                    raise ValueError("Markdown report differs from verified data or the selected language.")
            if args.write_report:
                write_new(args.write_report, content)
            report = {"task": args.task, "checked_file": str(args.directory), "issues": []}
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
