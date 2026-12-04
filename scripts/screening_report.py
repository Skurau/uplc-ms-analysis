"""Render the recorded target screen and NMR selections without recomputing peaks or ranks."""

from html import escape
import json


ZH = {
    "available": "参照峰可用", "reference_not_registered": "缺少已登记参照",
    "multiple_matching_reference_injections": "多针参照的身份均相符",
    "reference_role_or_method_mismatch": "参照角色或采集方法不符",
    "ambiguous_reference_without_window": "参照有多个峰区，缺少定位窗口",
    "no_unique_usable_reference_peak": "未得到唯一可用的参照峰",
    "unresolved_reference": "参照峰未定位", "no_separated_common_channel": "共同通道内两参照未分离",
    "no_comparable_response": "无可比响应", "screened": "已筛查", "screening_response": "有筛查响应",
    "undetermined": "未定", "overlapping_regions": "积分区域重叠", "matched": "已匹配",
    "ambiguous_peak": "有多个匹配峰", "no_matched_peak": "采集覆盖内无匹配峰",
    "insufficient_coverage": "采集覆盖不足", "area_qc_failed": "积分质量不合格",
    "uv_spectrum_unmatched": "UV 光谱不匹配", "not_added": "未加入",
    "selected": "已选样", "insufficient_samples": "符合条件的样品数不足",
    "needs_count": "待确定选样数量", "target_response_and_design": "目标响应和实验条件",
    "condition_design_only": "仅按条件覆盖选样", "none": "无", "matched_condition_pair": "单因素条件配对",
    "response_range": "覆盖目标响应范围", "condition_design_for_nmr_identification": "覆盖条件，供核磁鉴别",
    "complete": "已完成", "partial": "部分完成", "needs_information": "待补资料",
    "reference_supported": "参照峰支持", "candidate": "候选归属",
}

LIMITS_ZH = {
    "Target-specific responses require attributable analyte and internal-standard signals.": "计算目标响应需要能分别归属的产物峰和内标峰。",
    "Two distinct product responses have not both been established.": "两种产物的响应尚未分别建立。",
    "Requested yield requires a compatible independent calibration and a calibrated yield result.": "报告所要求的收率还需适用的独立校准及经校准的计算结果。",
    "Acquisition methods remain unverified for one or more injections.": "部分进样的方法仍待核实。",
    "No verified channel coverage supports the requested analysis.": "尚无适用于本任务且已核实的采集通道。",
    "The requested condition comparison has no pair with comparable measurements.": "本次条件比较未获得具有可比实测响应的配对。",
    "Structure hypotheses require separately documented chemical evidence and review.": "结构假说还需独立记录化学证据并复核。",
    "Condition-design selections support NMR identification; target amounts are unresolved.": "按实验条件选样供核磁鉴别，目标含量仍待测定。",
}


def cell(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        value = format(value, ".8g")
    elif isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return escape(str(value), quote=False).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def table(lines, header, rows):
    lines.extend(["", "| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"])
    lines.extend("| " + " | ".join(cell(v) for v in row) + " |" for row in rows)


def screening_report(scientific, language="en"):
    if language not in ("en", "zh"):
        raise ValueError(f"Unknown screening report language: {language}")
    zh = language == "zh"

    def term(token):
        return ZH.get(token, token) if zh else token.replace("_", " ") if token else None

    screen = scientific.get("target_screen") or {}
    samples = scientific.get("samples", [])
    selection = scientific.get("selection") or {}
    lines = ["# " + ("目标筛查与核磁选样" if zh else "Target screening and NMR selection"), "",
             ("整批状态 · " if zh else "Batch status · ") + cell(term(scientific.get("status")))]
    if screen:
        lines.extend(["", "筛查响应为同一 UV 通道下产物峰面积除以内标峰面积。完整精度及峰记录见 `scientific.json`。"
                      if zh else "Screening response is the product peak area divided by the internal-standard peak "
                      "area on the same UV channel. Full-precision values and peaks are in `scientific.json`."])
    if screen.get("status") == "no_registered_targets":
        lines.extend(["", "本批缺少已登记的目标参照，目标响应未定。" if zh else
                      "No target references were registered. Target responses remain undetermined."])
        table(lines, ("进样", "样品") if zh else ("Injection", "Sample"),
              [(s["injection_id"], s.get("sample_id")) for s in samples if s.get("role", "reaction") == "reaction"])

    for target in screen.get("targets", []):
        method = target["method_id"]
        details = [cell(term(target["status"]))]
        if target.get("identity_status") and target["status"] == "screened":
            details.append(("归属依据 · " if zh else "Assignment · ") + cell(term(target["identity_status"])))
        if target.get("wavelength_nm") is not None:
            details.append(f"{cell(target['wavelength_nm'])} nm · {cell(target['channel_id'])}")
        lines.extend(["", f"## {cell(method)} · {cell(target['target_id'])}", "", " · ".join(details)])
        reference_rows = []
        for component, name in (("product", "产物" if zh else "Product"),
                                ("internal_standard", "内标" if zh else "Internal standard")):
            spec = target.get("registered_references", {}).get(component, {})
            reference_rows.append((name, spec.get("reference_injection_id") or spec.get("ambiguous_references"),
                                   spec.get("uv_window_min"), target.get("reference_observations", {}).get(component),
                                   term(target["reference_status"].get(component))))
        table(lines, ("参照", "进样", "窗口 (min)", "峰编号", "状态") if zh else
              ("Reference", "Injection", "Window (min)", "Observation", "Status"), reference_rows)
        ranks = {r["injection_id"]: r["rank"] for r in target["ranking"]}
        rows = [(r["injection_id"], r.get("sample_id"), term(r.get("product_status")), r.get("product_observation_id"),
                 term(r.get("internal_standard_status")), r.get("internal_standard_observation_id"),
                 term(r["status"]), r.get("response"), ranks.get(r["injection_id"])) for r in target["rows"]]
        if not rows and target["status"] in ("unresolved_reference", "no_separated_common_channel"):
            for s in samples:
                if (s.get("role", "reaction") == "reaction" and s.get("method_id") == method
                        and ("reaction_ids" not in target or s.get("reaction_id") in target["reaction_ids"])):
                    rows.append((s["injection_id"], s.get("sample_id"), None, None, None, None,
                                 term(target["status"]), None, None))
        table(lines, ("进样", "样品", "产物状态", "产物峰", "内标状态", "内标峰", "判定", "面积比", "响应排名") if zh else
              ("Injection", "Sample", "Product status", "Product peak", "IS status", "IS peak", "Decision",
               "Area ratio", "Response rank"), rows)
        if target["pairs"]:
            table(lines, ("左侧进样", "右侧进样", "变化因素", "左值", "右值", "响应倍数（右/左）") if zh else
                  ("Left injection", "Right injection", "Factor", "Left level", "Right level", "Response fold (right/left)"),
                  [(p["left_injection_id"], p["right_injection_id"], p["factor"], p["left_value"], p["right_value"],
                    p["fold_change"]) for p in target["pairs"]])

    if selection and selection["status"] != "not_requested":
        selected = selection["selected"]
        lines.extend(["", "## " + ("核磁选样" if zh else "NMR selection"), "",
                      f"{cell(term(selection['status']))} · {len(selected)} / {cell(selection['requested_count'])} · "
                      f"{cell(term(selection['basis']))}"])
        if selected:
            table(lines, ("进样", "样品", "板/孔", "选样理由", "方法/目标", "面积比", "配对进样", "配对面积比", "因素") if zh else
                  ("Injection", "Sample", "Plate/well", "Selection reason", "Method/target", "Area ratio",
                   "Partner injection", "Partner ratio", "Factor"),
                  [(s["injection_id"], s.get("sample_id"), "/".join(str(s[k]) for k in ("plate_id", "well") if s.get(k)) or None,
                    term(s["reason"]), " / ".join(str(s[k]) for k in ("method_id", "target_id") if s.get(k)) or None,
                    s.get("response"), s.get("partner_injection_id"), s.get("partner_response"), s.get("factor")) for s in selected])
    notes = [note for note in scientific.get("limitations", []) if isinstance(note, str)]
    notes.extend(selection.get("limitations", []))
    if notes:
        lines.extend(["", "## " + ("结果限制" if zh else "Limitations"), ""])
        for note in dict.fromkeys(notes):
            lines.append("- " + cell(LIMITS_ZH.get(note, note) if zh else note))
    return "\n".join(lines) + "\n"
