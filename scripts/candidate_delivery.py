"""Render the candidate comparison into the analyst's workbook and conclusions."""

from collections import Counter
import json
from pathlib import Path
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from candidate_comparison import checked_min_fold, leader_decision, reviewed_area
from compact_delivery import matches_link
from delivery_language import label


BOOK_NAME = "candidate_results.xlsx"
SUMMARY_NAME = "candidate_summary.md"
V1 = "dual-polarity-candidates-v1"
V2 = "dual-polarity-candidates-v2"
V3 = "dual-polarity-candidates-v3"
REPORT_NAME = re.compile(r"results?|summary|conclusions?|comparisons?|ranking|主表|汇总|结论|排名|排序|条件比较|结果", re.I)
STATUS = {
    "comparable": ("Comparable", "可比较"), "single_injection": ("Single injection", "单针观察"),
    "not_comparable": ("Comparison withheld", "暂缓比较"), "concordant_leader": ("Both polarities agree", "两极性一致"),
    "paired_candidate": ("Paired candidate", "有双极性候选"), "ambiguous_pair": ("Ambiguous pair", "配对有歧义"),
    "no_qualifying_pair": ("No qualifying pair", "无合格配对"), "not_reaction": ("Non-reaction sample", "非反应样品"),
    "missing_target_ions": ("Missing target ions", "缺少目标离子"), "unverified_method": ("Unverified method", "方法未核实"),
    "read_failed": ("Read failed", "读取失败"), "missing_target_channel": ("Target channel missing", "缺少目标通道"),
    "target_not_sampled": ("Target mass window not sampled", "目标质量窗无采样点"),
    "insufficient_target_sampling": ("Target sampling insufficient", "目标质量窗有效采样不足"),
    "single_polarity_signal": ("Single-polarity signal", "单极性目标质量线索"),
    "single_polarity_no_peak": ("Single registered polarity sampled, no qualifying peak", "已采登记的单极目标，未见合格峰"),
    "matched_across_injections": ("Matched across injections", "同极性跨针匹配"),
    "ambiguous_match": ("Ambiguous correspondence", "跨针归属有歧义"),
    "ion_not_registered": ("Opposite ion not registered", "另一极未登记"),
    "no_detected_counterpart": ("No qualifying opposite peak", "另一极已采，未见对应峰"),
    "unpaired_rt": ("Opposite peaks outside pairing criteria", "另一极有峰，保留时间或积分窗不符合配对"),
    "target_dependent": ("Varies by target", "依目标而异"),
    "acquired": ("Sampled", "已采到目标质量窗"),
    "blank_coelution": ("Coeluting signal in a blank", "同通道空白有共洗脱信号"),
    "blank_coverage_unverified": ("Blank coverage unverified", "同方法空白的目标通道或时间窗覆盖不足"),
    "incomplete_condition_pairs": ("Incomplete single-factor comparisons", "同一变量的条件对不完整"),
    "comparison_limited": ("Recorded comparison limitations", "条件比较存在限制"),
    "min_fold_not_registered": ("Minimum fold not registered", "未预登记最小倍数"),
    "invalid_response_fold": ("Invalid response fold", "响应倍数无效"),
    "registered_margin_met": ("Registered margin met", "达到预登记最小倍数"),
    "margin_or_direction_not_met": ("Margin or polarity agreement insufficient", "倍数或极性方向未达要求"),
    "raw_area": ("Raw area", "原始面积"), "internal_standard_ratio": ("Internal-standard ratio", "内标面积比"),
}


def display(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(", ", ": "))
    return value


def condition_text(sample):
    return ", ".join(f"{key}={display(value)}" for key, value in sorted(sample["conditions"].items())) or None


def sampling_counts(comparison):
    return Counter(side["status"] for sample in comparison["samples"]
                   for evidence in sample["sampling_evidence"].values() for side in evidence.values())


def substrate_summary(samples, language):
    en = language == "en"
    substrates, reaction_groups = {}, {}
    unassigned = 0
    for sample in samples:
        if sample["status"] == "not_reaction":
            continue
        identifier = sample["conditions"].get("substrate_id")
        if identifier not in (None, "", [], {}):
            scope = substrates
        elif sample["reaction_id"] not in (None, ""):
            scope, identifier = reaction_groups, sample["reaction_id"]
        else:
            unassigned += 1
            continue
        identifier = str(display(identifier))
        scope[identifier] = scope.get(identifier, False) or bool(sample["paired_group_ids"])
    lines = []
    for scope, title in ((substrates, ("registered substrates", "个登记底物")),
                         (reaction_groups, ("reaction groups without a substrate identifier", "个未登记底物标识的反应组"))):
        if not scope:
            continue
        positive = sorted(k for k, detected in scope.items() if detected)
        if en:
            text = f"{len(positive)} of {len(scope)} {title[0]} have dual-polarity candidates."
        else:
            text = f"{len(scope)} {title[1]}中，{len(positive)} 个有双极性候选。"
        if positive:
            text += (" " if en else "") + ("; " if en else "、").join(positive) + ("." if en else "。")
        lines.append(text)
    if unassigned:
        lines.append((f"{unassigned} reaction injections lack a registered substrate and reaction group." if en else
                      f"{unassigned} 针反应样品缺少底物标识和反应分组。"))
    return lines


def other_report_issues(directory, expected):
    """Detect competing result tables or conclusions; allow ordinary notes and evidence attachments."""
    issues = []
    for path in sorted(directory.rglob("*")):
        ext = path.suffix.lower()
        if path in expected or not path.is_file() or ext not in {".xlsx", ".xlsm", ".xls", ".ods", ".md", ".pdf"}:
            continue
        claims_results = REPORT_NAME.search(path.stem)
        if not claims_results and ext == ".md":
            with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
                claims_results = any(REPORT_NAME.search(line.lstrip("# ")) for line in stream if line.startswith("# "))
        if not claims_results and ext in {".xlsx", ".xlsm"} and not path.name.startswith("~$"):
            other = load_workbook(path, read_only=True)
            try:
                claims_results = any(REPORT_NAME.search(title) or title == "Conditions" for title in other.sheetnames)
            finally:
                other.close()
        if claims_results:
            issues.append(f"{path.relative_to(directory)}: competing result report; specify the authoritative delivery.")
    return issues


def candidate_tables(scientific, language="en", *, evidence_pdf=None):
    if language not in ("en", "zh"):
        raise ValueError("Candidate report language must be en or zh.")
    en = language == "en"
    comparison = scientific["candidate_comparison"]
    if comparison["protocol"] not in (V1, V2, V3):
        raise ValueError(f"Unsupported candidate protocol: {comparison['protocol']}")
    current = comparison["protocol"] in (V2, V3)
    gated = comparison["protocol"] == V3
    min_fold = checked_min_fold(comparison["parameters"]["min_leader_fold"]) if gated else None
    samples = {s["injection_id"]: s for s in comparison["samples"]}
    observations = {o["observation_id"]: o for o in scientific["observations"]}
    groups = comparison["groups"]

    def term(code):
        if code is None:
            return None
        return STATUS[code][0 if en else 1]

    def headers(english, chinese):
        return (english if en else chinese).split("|")

    main = [headers("Reaction|Target|Method|Peak group|Group RT (min)|Comparable pairs|Decision|Preferred injection|Preferred conditions|Substrate|Positive m/z|Negative m/z|Blank observations",
                    "反应|目标|方法|峰组|峰组保留时间（min）|可比条件对数|判定|两极性一致的进样|两极性一致的条件|底物|正离子 m/z|负离子 m/z|空白观测编号")]
    peaks = [headers("Reaction|Target|Peak group|Injection|Conditions|Polarity|Observation|Apex RT (min)|Start (min)|End (min)|Raw area|Response|Response basis|IS observation|IS raw area|Review issues|Intensity unit",
                     "反应|目标|峰组|进样|条件|极性|观测编号|峰顶（min）|起点（min）|终点（min）|原始面积|响应|响应依据|内标观测编号|内标原始面积|复核事项|强度单位")]
    pairs = [headers("Reaction|Target|Peak group|Factor|Left injection|Left condition|Right injection|Right condition|Positive fold (R/L)|Negative fold (R/L)|Stronger injection|Stronger conditions|Limitations",
                     "反应|目标|峰组|比较变量|左侧进样|左侧条件|右侧进样|右侧条件|正离子倍数（右/左）|负离子倍数（右/左）|较强进样|较强条件|比较限制")]
    if current:
        coverage = [headers("Injection|Reaction|Target|Polarity|Coverage|Instrument channels|Segment counts|Recorded RT range (min)",
                            "进样|反应|目标|极性|采样状态|仪器通道|各状态分段数|记录保留时间范围（min）")]
        for inj, s in samples.items():
            for target, evidence in sorted(s["sampling_evidence"].items()):
                for side, sign in (("positive", "+"), ("negative", "-")):
                    d = evidence[side]
                    coverage.append([inj, s["reaction_id"], target, sign, term(d["status"]),
                                     ", ".join(d["channel_ids"]) or None, display(d["segment_counts"]) or None,
                                     display(d.get("rt_interval_min"))])
        main[0][7:9] = headers("Injection with highest observed response in both polarities|Conditions for this injection",
                                "本次两极性响应均最高的进样|该进样条件")
        pairs[0][10:12] = headers("Injection higher in both polarities|Conditions for this injection",
                                  "本次两极性响应均较高的进样|该进样条件")
    if gated:
        main[0][7:9] = headers("Injection meeting the registered margin|Conditions for this injection",
                               "达到预登记倍数的进样|该进样条件")
        main[0] += headers("Registered minimum fold|Leader assessment|Blank coverage by injection and polarity",
                           "预登记最小倍数|进样判定依据|各空白进样及极性的覆盖核查")
    rts = {}
    for group in groups:
        key = [group["reaction_id"], group["target_id"], group["group_id"]]
        winner = group["observed_leader_injection_id"] if current else group["preferred_injection_id"]
        if gated and (winner, group["leader_status"]) != leader_decision(group, min_fold):
            raise ValueError(f"{key[2]}: reported group leader conflicts with comparison evidence.")
        if gated and winner is not None:
            members = {m["injection_id"]: m for m in group["members"]}
            for c in group["comparisons"]:
                left, right = (members[c[s + "_injection_id"]] for s in ("left", "right"))
                for side in ("positive", "negative"):
                    responses = [m[side + "_response"] for m in (left, right)]
                    measured = [observations[m[side + suffix]] for m in (left, right)
                                for suffix in ("_observation_id", "_normalizer_id") if m.get(side + suffix)]
                    if (any(m["issues"] for m in (left, right)) or
                            any(not reviewed_area(o) for o in measured)
                            or any(r is None or r <= 0 for r in responses)
                            or responses[1] / responses[0] != c[side + "_fold"]):
                        raise ValueError(f"{key[2]}: reported group leader conflicts with measured responses.")
        if current and (group["preferred_injection_id"] is not None or group["status"] == "concordant_leader"):
            raise ValueError(f"{key[2]}: uncalibrated observations do not support a preferred condition.")
        first = samples[group["members"][0]["injection_id"]]
        main.append(key[:2] + [group["method_id"], key[2], group["rt_min"], len(group["comparisons"]),
                                term(group["status"]), winner, condition_text(samples[winner]) if winner else None,
                                display(first["conditions"].get("substrate_id")), group["positive_mz"], group["negative_mz"],
                                ", ".join(group["blank_observation_ids"]) or None])
        if gated:
            main[-1] += [min_fold, term(group["leader_status"]), display(group["blank_check"]) if group["blank_check"] else None]
        for m in group["members"]:
            inj = m["injection_id"]
            apexes = []
            for side, polarity in (("positive", "+"), ("negative", "-")):
                obs_id = m[f"{side}_observation_id"]
                obs = observations[obs_id]
                if obs["injection_id"] != inj:
                    raise ValueError(f"{obs_id} does not belong to {inj}")
                apexes.append(obs["rt_min"])
                ref = m[f"{side}_normalizer_id"]
                peaks.append(key + [inj, condition_text(samples[inj]), polarity, obs_id, obs["rt_min"],
                                    obs.get("left_rt_min"), obs.get("right_rt_min"), obs["area"],
                                    m[f"{side}_response"], term(m[f"{side}_basis"]), ref, observations.get(ref, {}).get("area"),
                                    ", ".join(m["issues"]) or None, obs.get("intensity_unit")])
            rts[inj, key[2]] = sum(apexes) / 2
        for c in group["comparisons"]:
            stronger = c["observed_stronger_injection_id"] if current else c["stronger_injection_id"]
            pairs.append(key + [c["factor"], c["left_injection_id"], display(c["left_value"]), c["right_injection_id"],
                                display(c["right_value"]), c["positive_fold"], c["negative_fold"], stronger,
                                condition_text(samples[stronger]) if stronger else None, ", ".join(c["limitations"]) or None])

    fields = ["Name", "Source_ID", "Candidate_RT_min", "Decision"]
    results = [[label(k, language) for k in fields] +
               headers("Reaction|Method|Conditions|Paired groups|All paired RTs (min)|Ambiguous observations|Decision per target|Single-polarity observations|Sampling evidence",
                       "反应|方法|条件|配对峰组|全部配对峰保留时间（min）|歧义观测编号|各目标判定|单极性观测编号|采样证据")]
    if evidence_pdf:
        results[0].append(label("Evidence_Page", language))
    for page, (inj, sample) in enumerate(samples.items(), 1):
        ids = sample["paired_group_ids"]
        times = [rts[inj, gid] for gid in ids]
        row = [sample["sample_id"] or inj, inj, times[0] if len(times) == 1 else None, term(sample["status"]),
               sample["reaction_id"], sample["method_id"], condition_text(sample), ", ".join(ids) or None,
               ", ".join(f"{rt:.6f}" for rt in times) or None, ", ".join(sample["ambiguous_observation_ids"]) or None,
               ", ".join(f"{k}={term(v)}" for k, v in sorted(sample["target_statuses"].items())) or None,
               ", ".join(sample.get("single_polarity_observation_ids", [])) or None,
               display(sample.get("sampling_evidence")) if sample.get("sampling_evidence") else None]
        results.append(row + ([page] if evidence_pdf else []))
    tables = {label("Conditions", language): main, label("Results", language): results,
              ("Candidate peaks" if en else "候选峰"): peaks, ("Condition pairs" if en else "条件对"): pairs}
    if current:
        tables["Target sampling" if en else "目标采样"] = coverage
        leads = [headers("Reaction|Target|Method|Polarity|Target m/z|Group|Cross-injection status|Injection|Conditions|Observation|Apex (min)|Start (min)|End (min)|Raw area|Response|Response basis|IS observation|Counterpart|Counterpart per target|Blank observations|Review issues",
                         "反应|目标|方法|极性|目标 m/z|峰组|跨针归属|进样|条件|观测编号|峰顶（min）|起点（min）|终点（min）|原始面积|响应|响应依据|内标观测编号|另一极证据|各目标另一极证据|空白观测编号|复核事项")]
        trends = [headers("Reaction|Target|Polarity|Group|Factor|Left injection|Left condition|Right injection|Right condition|Left response|Right response|Basis|Observed fold (R/L)|Limitations",
                          "反应|目标|极性|峰组|比较变量|左侧进样|左侧条件|右侧进样|右侧条件|左侧响应|右侧响应|响应依据|本次倍数（右/左）|比较限制")]
        for g in comparison["single_polarity_groups"]:
            for m in g["members"]:
                obs = observations[m["observation_id"]]
                inj = m["injection_id"]
                if obs["injection_id"] != inj:
                    raise ValueError(f"{m['observation_id']} does not belong to {inj}")
                leads.append([g["reaction_id"], g["target_id"], g["method_id"], g["polarity"], g["mz"], g["group_id"],
                              term(g["status"]), inj, condition_text(samples[inj]), m["observation_id"], m["rt_min"],
                              obs.get("left_rt_min"), obs.get("right_rt_min"), obs["area"], m["response"],
                              term(m["response_basis"]), m["normalizer_observation_id"], term(m["counterpart_status"]),
                              display(m.get("counterpart_by_target")) or None, ", ".join(g["blank_observation_ids"]) or None,
                              ", ".join(m["issues"]) or None])
            for c in g["comparisons"]:
                trends.append([g["reaction_id"], g["target_id"], g["polarity"], g["group_id"], c["variable"],
                               c["left_injection_id"], display(c["left_value"]), c["right_injection_id"], display(c["right_value"]),
                               c["left_response"], c["right_response"], term(c["response_basis"]), c["ratio"],
                               ", ".join(c["limitations"]) or None])
        tables["Single-polarity leads" if en else "单极性线索"] = leads
        tables["Single-polarity comparisons" if en else "单极性条件对"] = trends
    return tables


def candidate_summary(scientific, language="en"):
    comparison = scientific["candidate_comparison"]
    tables = candidate_tables(scientific, language)
    main = tables[label("Conditions", language)]
    summary = comparison["summary"]
    counts = (summary["paired_injections"], summary["injections"], summary["comparable_groups"], summary["peak_groups"])
    en = language == "en"
    lines = ["# Candidate signal comparison" if en else "# 候选信号条件比较", "",
             *substrate_summary(comparison["samples"], language), "",
             (("{} of {} injections contain paired candidates. {} of {} peak groups have comparable conditions." if en
              else "{} / {} 针有双极性候选，{} / {} 个峰组可比较条件。").format(*counts)), "",
             ("The workbook lists both polarities, their response bases and each same-peak comparison. "
              "A preferred condition requires agreement in both polarities. Peak signals have no yield calibration."
              if en else "工作簿列出两种极性的响应、计算依据和同峰条件比较。仅当两极性一致时列出首选条件。峰响应未经收率校准。")]
    if comparison["protocol"] in (V2, V3):
        single = summary["single_polarity_groups"]
        recurring = summary["recurring_single_polarity_groups"]
        lines[-1] = (f"{single} single-polarity groups include {recurring} matched across injections. " if en else
                     f"单极性线索共 {single} 组，其中 {recurring} 组有同极性跨针匹配。")
        lines += ["", ("The condition table describes the observed ordering of responses in this run. "
                      "A reproducible condition advantage requires a calibrated minimum difference and independent reaction replicates. "
                      "Peak identities and yields require separate evidence." if en else
                      "条件表列出本次进样的响应次序。确认条件优势需要经校准的最小有效差和独立反应重复。产物身份和收率需另行验证。")]
        if comparison["protocol"] == V3:
            threshold = comparison["parameters"]["min_leader_fold"]
            rule = (f"Registered minimum fold for each polarity: {threshold:g}." if en else
                    f"每个极性预登记的最小响应倍数为 {threshold:g}。") if threshold is not None else (
                    "No minimum fold was registered. The condition table leaves the leading injection blank." if en else
                    "本批未预登记最小响应倍数，条件主表的达标进样留空。")
            lines[-1] = rule + (" Measured folds are in the condition-pair table. Reproducibility requires independent reaction replicates."
                                if en else " 各条件对的实测倍数见条件对表。确认可重复性需独立反应重复。")
        coverage = sampling_counts(comparison)
        if coverage:
            counts_text = ", ".join(f"{STATUS[k][0]} {v}" for k, v in sorted(coverage.items())) if en else "、".join(
                f"{STATUS[k][1]} {v}" for k, v in sorted(coverage.items()))
            lines += ["", (f"Sampling by injection, target and polarity: {counts_text}." if en else
                          f"按进样、目标及极性计数，{counts_text}。")]
    if len(main) > 1:
        fields = (0, 9, 1, 3, 4, 6, 7, 8, 14) if comparison["protocol"] == V3 else (0, 9, 1, 3, 4, 6, 7, 8)
        lines += ["", "| " + " | ".join(main[0][i] for i in fields) + " |", "|" + "---|" * len(fields)]
        for row in main[1:]:
            def markdown(value):
                if value is None:
                    return ""
                text = f"{value:.6f}" if isinstance(value, float) else str(value)
                return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")
            lines.append("| " + " | ".join(markdown(row[i]) for i in fields) + " |")
    return "\n".join(lines) + "\n"


def write_candidate_sheets(book, scientific, *, language="en", evidence_pdf=None):
    tables = candidate_tables(scientific, language, evidence_pdf=evidence_pdf)
    if (book.sheetnames == ["Sheet"] and book.active.max_row == book.active.max_column == 1
            and book.active["A1"].value is None and not book.active["A1"].has_style):
        del book["Sheet"]
    if set(tables).intersection(book.sheetnames):
        raise ValueError("Candidate sheet names already exist in the workbook.")
    for index, (title, rows) in enumerate(tables.items()):
        sheet = book.create_sheet(title, index)
        for row, values in enumerate(rows, 1):
            for col, value in enumerate(values, 1):
                cell = sheet.cell(row, col, value)
                if isinstance(value, str):
                    cell.data_type = "s"
        if title == label("Results", language) and evidence_pdf:
            for row in range(2, len(rows) + 1):
                sheet.cell(row, len(rows[0])).hyperlink = f"{evidence_pdf}#page={row - 1}"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for col, values in enumerate(zip(*rows), 1):
            width = max(len(str(v or "").encode("utf-8")) for v in values)
            sheet.column_dimensions[get_column_letter(col)].width = min(64, max(12, width + 2))


def candidate_workbook_issues(book, scientific, *, language="en", evidence_pdf=None):
    tables = candidate_tables(scientific, language, evidence_pdf=evidence_pdf)
    if book.sheetnames != list(tables):
        return ["Candidate workbook sheets or their order differ from the scientific record."]
    issues = []
    for title, rows in tables.items():
        sheet = book[title]
        if (sheet.max_row != len(rows) or sheet.max_column != len(rows[0]) or sheet.sheet_state != "visible"
                or any(d.hidden for d in (*sheet.row_dimensions.values(), *sheet.column_dimensions.values()))):
            issues.append(f"{title}: candidate table dimensions or visibility differ.")
            continue
        for cells, expected_row in zip(sheet.rows, rows):
            for cell, expected in zip(cells, expected_row):
                actual = cell.value
                # Excel writes numeric values with up to 16 significant decimal digits.
                if type(expected) in (int, float):
                    same = type(actual) in (int, float) and actual in (expected, float(format(expected, ".16g")))
                else:
                    same = actual == expected and cell.data_type != "f"
                if not same or cell.number_format != "General":
                    issues.append(f"{title}!{cell.coordinate}: reported value differs from the scientific record.")
                    break
            if (evidence_pdf and title == label("Results", language) and cells[0].row > 1
                    and not matches_link(cells[-1], evidence_pdf, cells[0].row - 1)):
                issues.append(f"{title}!{cells[-1].coordinate}: evidence link differs from source order.")
    return issues


def write_candidate_delivery(directory, scientific, *, language="en"):
    """Create a new results workbook and summary. Both are independently replayable."""
    directory = Path(directory)
    summary = candidate_summary(scientific, language)
    book = Workbook()
    del book[book.active.title]
    created = []
    try:
        write_candidate_sheets(book, scientific, language=language)
        with (directory / BOOK_NAME).open("xb") as out:
            created.append(Path(out.name))
            book.save(out)
        with (directory / SUMMARY_NAME).open("x", encoding="utf-8", newline="\n") as out:
            created.append(Path(out.name))
            out.write(summary)
    except BaseException:
        for path in created:
            path.unlink()
        raise
    finally:
        book.close()


def validate_delivery(directory, scientific, *, language=None):
    """Check the run's published tables and narrative against its scientific record."""
    directory = Path(directory)
    missing = [name for name in (BOOK_NAME, SUMMARY_NAME) if not (directory / name).is_file()]
    if missing:
        return [f"Missing candidate delivery: {name}" for name in missing]
    book = load_workbook(directory / BOOK_NAME)
    try:
        language = language or ("zh" if label("Results", "zh") in book.sheetnames else "en")
        issues = candidate_workbook_issues(book, scientific, language=language)
    finally:
        book.close()
    if (directory / SUMMARY_NAME).read_text(encoding="utf-8-sig") != candidate_summary(scientific, language):
        issues.append(f"{SUMMARY_NAME}: conclusions differ from the scientific record.")
    issues.extend(other_report_issues(directory, {directory / BOOK_NAME, directory / SUMMARY_NAME}))
    return issues
