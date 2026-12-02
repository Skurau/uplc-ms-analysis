"""Check the structure of a four-file UPLC-MS delivery without saving it."""

import argparse
from datetime import date, datetime, time
import json
from pathlib import Path
import re
from math import isfinite
from zipfile import BadZipFile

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


def find_deliverables(directory):
    files = {}
    project_releases = set()
    for number, (label, extension) in FILE_NAMES.items():
        candidates = list(directory.glob(f"*_{number}_{label}_*{extension}"))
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


def inspect_summary(path, evidence_pages, issues):
    from openpyxl import load_workbook

    book = load_workbook(path, data_only=False)
    try:
        if book.sheetnames != ["Results", "Dictionary"]:
            issues.append("04: expected Results, Dictionary in that order.")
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
        results = book["Results"]
        if len(results.tables) != 1 or results.auto_filter.ref:
            issues.append("04 Results: expected one Excel table and no overlapping sheet AutoFilter.")
        columns = {}
        for cell in results[1]:
            key = cell.value
            if isinstance(key, str) and key:
                if key in columns:
                    issues.append(f"04 Results: duplicate header {key}.")
                columns[key] = cell.column
        if any(key.casefold() == "quan_trace" for key in columns):
            issues.append("04 Results: Quan_Trace must be absent.")
        for field in REQUIRED:
            if field not in columns:
                issues.append(f"04 Results: missing field {field}.")
            elif results.column_dimensions[results.cell(1, columns[field]).column_letter].hidden:
                issues.append(f"04 Results: required field {field} is hidden.")
        seen_sources = set()
        last_page = 0
        count = 0
        date_fields = {"Acq_Date": (date, datetime), "Acq_Time": (time,)}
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
        return count
    finally:
        book.close()


def inspect(directory):
    from openpyxl import load_workbook
    from pypdf import PdfReader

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
    records = inspect_summary(files["04"], page_counts["02"], issues)
    return {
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


def tracking_report(data, withheld=()):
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
    lines = ["# 副产物特征追踪", "", f"特征组 {len(groups)}，观测 {len(observations)}。",
             "", "## 条件比较", "", "变化方向沿左侧进样到右侧进样。响应基准见各行。", ""]
    if withheld:
        lines += ["鉴定反馈要求重新归组，以下特征暂停条件比较：" + "、".join(withheld) + "。", ""]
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
        lines.append(f"- {gid} · {comparison['variable']} {comparison['left_value']} → {comparison['right_value']} · "
                     f"{comparison['left_injection_id']} → "
                     f"{comparison['right_injection_id']} · {comparison['left_response']} → "
                     f"{comparison['right_response']} · {comparison['direction']} · {comparison['response_basis']} · "
                     f"{comparison['comparison_status']} · {', '.join(comparison['limitations']) or '无已记录限制'}")
    if not shown:
        lines.append("无满足比较条件的记录。")
    lines += ["", "## 特征与进样", ""]
    for group in groups.values():
        lines.append(f"- {group['group_id']} · {group['method_id']} / {group['channel_id']} · "
                     f"RT {group['rt_min']} min · 观测 {', '.join(group['observation_ids'])}")
    if not groups:
        lines.append("无已归组特征。")
    lines += ["", "## 响应与状态", ""]
    for (gid, inj), cell in matrix.items():
        response = cell["response"] if cell["response"] is not None else "—"
        lines.append(f"- {gid} · {inj} · {cell['status']} · {response} · {cell['response_basis'] or '—'}")
    return "\n".join(lines) + "\n"


def structure_report(review, tracking):
    current = verify_review(review, tracking)
    tracking_report(tracking, current["withhold_comparison_groups"])
    features = {f["group_id"]: f for f in current["assessment"]["features"]}
    actions = {"prioritize_isolation": "优先分离", "collect_evidence": "先补证据", "defer": "暂缓",
               "regroup_then_reassess": "重新归组后复评", "identified_in_selected_sample": "所选样品已有鉴定"}
    lines = ["# 未知峰结构假说与分离顺序", "", f"第 {current['revision']} 版。{current['assessment']['reason']}", ""]
    for item in current["queue"]:
        gid = item["group_id"]
        feature = features[gid]
        lines += [f"## {gid} · {actions[item['action']]}", "",
                  f"选样 {item['selected_injection_id'] or '待选'}（观测 {item['selected_observation_id'] or '待选'}）。{feature['sample_reason']}",
                  "", f"预期新颖性 {item['expected_novelty']}。{feature.get('novelty_reason', '尚未评估。')}",
                  "", f"反应来源 {feature['reaction_source']}。谱图来源 {feature['spectrum_source']}。",
                  "", f"文献核查 {feature['literature_review']}", "", f"下一步 {feature['next_action']}", ""]
        candidate_info = {candidate["candidate_id"]: candidate for candidate in feature["candidates"]}
        for result in item["candidates"]:
            candidate = candidate_info[result["candidate_id"]]
            lines += [f"- {candidate['candidate_id']} · {result['status_in_selected_sample']} · "
                      f"{candidate['structure_or_class']} · {candidate['reaction_basis']}",
                      f"  区分实验 {candidate['next_test']}"]
            for ev in candidate["evidence"]:
                lines.append(f"  - {ev['direction']} · {ev['kind']} · {ev['finding']}（{ev['source']}）")
            for ev in result["feedback_by_observation"]:
                lines.append(f"  - 鉴定反馈 {ev['observation_id']} · {ev['outcome']} · {ev['finding']}（{ev['source']}）")
        if not feature["candidates"]:
            lines.append("当前证据只支持保存特征，尚无可检验的结构候选。")
        lines.append("")
    if current["withhold_comparison_groups"]:
        lines += ["## 等待重新计算的条件比较", "", "、".join(current["withhold_comparison_groups"]), ""]
    if current["unreviewed_groups"]:
        lines += ["## 本轮未选特征", "", "、".join(current["unreviewed_groups"]), ""]
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--task", choices=("known_target", "feature_tracking", "structure_hypothesis"),
                        default="known_target")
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
                report = inspect(args.directory)
            except (BadZipFile, InvalidFileException, PdfReadError) as exc:
                parser.exit(2, f"{exc}\n")
        else:
            data = read_json(args.directory)
            if args.task == "structure_hypothesis":
                if not args.tracking:
                    parser.error("--tracking is required to replay a structure review.")
                if args.review:
                    parser.error("--review applies to feature-tracking reports.")
                content = structure_report(data, read_json(args.tracking))
            else:
                if args.tracking:
                    parser.error("--tracking is used only for a structure review.")
                withheld = verify_review(read_json(args.review), data)["withhold_comparison_groups"] if args.review else []
                content = tracking_report(data, withheld)
            if args.report and args.report.read_text(encoding="utf-8-sig") != content:
                raise ValueError("Markdown report differs from verified data.")
            if args.write_report:
                write_new(args.write_report, content)
            report = {"task": args.task, "checked_file": str(args.directory), "issues": []}
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
