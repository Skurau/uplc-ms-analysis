"""Display labels for new reports. Source identifiers and data values are kept verbatim."""

COLUMN_LABELS = {
    "Name": "样品名称",
    "Source_ID": "进样标识",
    "Substrate": "底物",
    "Additive": "添加剂",
    "Peak_Group": "峰组",
    "Group_RT_min": "峰组保留时间（min）",
    "Candidate_RT_min": "候选峰保留时间（min）",
    "Other_Paired_RT_min": "其他配对峰保留时间（min）",
    "Decision": "判定",
    "Evidence_Page": "证据页码",
    "Response": "响应",
    "Relative_Yield": "相对收率",
    "Yield": "收率",
    "Target_mz_pos": "正离子目标 m/z",
    "Target_mz_neg": "负离子目标 m/z",
    "Plate_Well": "板号及孔位",
    "HTE_Plate_Number": "板号",
    "Well": "孔位",
    "Role": "样品角色",
    "Primary_IS": "主内标",
    "P_RT_min": "产物保留时间（min）",
    "P_Area": "产物峰面积",
    "IS_RT_min": "内标保留时间（min）",
    "IS_Area": "内标峰面积",
    "Response_Status": "响应状态",
    "Review_Status": "复核状态",
    "Quant_Validity": "定量有效性",
    "Injection_Volume_uL": "进样量（µL）",
    "Quant_Wavelength_nm": "定量波长（nm）",
    "Actual_Wavelength_nm": "实际采集波长（nm）",
    "Acq_Date": "采集日期",
    "Acq_Time": "采集时间",
    "Quan_Trace": "定量曲线",
    "Product_SMILES": "产物 SMILES",
    "Product_Formula": "产物分子式",
    "Product_Structure_Ref": "产物结构来源",
    "Evidence_Grade": "证据等级",
}

_LABELS = {
    **COLUMN_LABELS,
    "Results": "结果",
    "Conditions": "条件比较",
    "Dictionary": "字段说明",
    "Single-condition detections": "单条件检出",
    "Detected": "检出",
    "Verified not detected": "已核实未检出",
    "Indeterminate": "无法判定",
}


def label(key, language="en"):
    if language in ("en", None):
        return key
    if language == "zh":
        return _LABELS[key]
    raise ValueError("Delivery language must be en or zh.")


def check_pdf_language(reader, language, issues, pdf_name):
    if language is None:
        return
    tag = reader.root_object.get("/Lang")
    if not isinstance(tag, str) or tag.lower().split("-")[0] != language:
        issues.append(f"{pdf_name}: PDF catalog /Lang should declare {language}, found {tag!r}.")
