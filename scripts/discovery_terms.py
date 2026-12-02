"""Display terms for feature tracking and structure review reports."""

# Only translate tokens produced by the analysis pipeline. Other values are source text.
ZH = {
    "increase": "升高", "decrease": "降低", "equal": "相同",
    "provisional": "暂定", "comparable_response": "响应可比",
    "raw_area": "原始峰面积", "internal_standard_ratio": "内标面积比",
    "invalid_internal_standard": "内标无效", "incompatible_standard_unit": "内标单位不相容",
    "incompatible_standard_function": "内标采集函数不相容",
    "incompatible_standard_wavelength": "内标波长不相容",
    "sample_preparation_comparability_unverified": "样品制备的可比性待核实",
    "intensity_unit_unverified": "强度单位待核实",
    "standard_acquisition_function_unverified": "内标采集函数待核实",
    "provisional_region_area": "区域面积暂定", "signal_observed_in_blank": "空白中观察到信号",
    "detected": "检出", "ambiguous_match": "匹配有歧义", "different_method": "采集方法不同",
    "no_matched_peak": "无匹配峰", "outside_reported_coverage": "超出已报告的采集范围",
    "coverage_unknown": "采集范围未知", "acquired": "已采集", "channel_not_sampled": "通道未采样",
    "insufficient_points": "采样点不足", "duplicate_export": "重复导出",
    "channel_processing_failed": "通道处理失败", "read_or_processing_failed": "读取或处理失败",
    "prioritize_isolation": "优先分离", "collect_evidence": "先补证据", "defer": "暂缓",
    "regroup_then_reassess": "重新归组后复评", "identified_in_selected_sample": "所选样品已有鉴定",
    "high": "高", "medium": "中", "low": "低", "unassessed": "未评估",
    "hypothesis": "待验证假说", "identified": "已鉴定", "supported": "得到支持",
    "rejected": "已排除", "inconclusive": "无法判定",
    "supports": "支持", "contradicts": "与假说矛盾", "ambiguous": "有歧义",
    "ms1": "一级质谱", "uv": "紫外光谱", "rt": "保留时间", "hrms": "高分辨质谱",
    "msms": "串联质谱", "nmr": "核磁共振", "standard": "标准品", "literature": "文献",
    "control": "对照", "reaction": "反应", "other": "其他",
}

EN = {
    "equal": "unchanged", "raw_area": "raw peak area", "internal_standard_ratio": "internal standard area ratio",
    "invalid_internal_standard": "invalid internal standard",
    "sample_preparation_comparability_unverified": "comparability of sample preparation unverified",
    "standard_acquisition_function_unverified": "internal standard acquisition function unverified",
    "regroup_then_reassess": "Regroup and reassess", "identified_in_selected_sample": "Identified in the selected sample",
    "prioritize_isolation": "Prioritize isolation", "collect_evidence": "Collect evidence", "defer": "Defer",
    "ms1": "MS1", "uv": "UV", "rt": "retention time", "hrms": "HRMS", "msms": "MS/MS",
    "nmr": "NMR", "standard": "reference standard",
}


def report_term(value, language):
    if language == "zh":
        return ZH.get(value, value)
    if language == "en" and value in ZH:
        return EN.get(value, value.replace("_", " "))
    return value
