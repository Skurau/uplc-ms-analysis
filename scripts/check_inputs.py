"""Check inputs for a known-target UPLC-MS batch without opening or changing raw data."""

import argparse
import json
from pathlib import Path
import re


def text(value):
    return value.strip() if isinstance(value, str) else ""


def identified(record):
    return isinstance(record, dict) and any(
        text(record.get(key)) for key in ("smiles", "formula", "structure_ref")
    )


def inspect(manifest, base):
    missing = []
    limits = []

    def issue(findings, scope, item, action):
        findings.append({"scope": scope, "item": item, "action": action})

    layout = manifest.get("layout")
    if layout not in ("plate", "individual"):
        issue(missing, "batch", "layout", "说明按孔板还是按独立样品分析。")
    samples = manifest.get("samples")
    reactions = manifest.get("reactions")
    if not isinstance(samples, list) or not samples:
        issue(missing, "batch", "sample_mapping", "提供采集文件或进样 ID 与样品的对应关系；孔板另需板号和孔位。")
        samples = []
    if not isinstance(reactions, dict):
        reactions = {}

    seen_injections = set()
    seen_slots = set()
    seen_records = set()
    affected = {}
    for index, sample in enumerate(samples, 1):
        if not isinstance(sample, dict):
            issue(missing, f"sample #{index}", "sample_mapping", "提供可核对的样品记录。")
            continue
        sample_id = text(sample.get("sample_id"))
        injection = text(sample.get("injection_id"))
        data_file = text(sample.get("data_file"))
        plate_id = text(sample.get("plate_id"))
        well = text(sample.get("well")).upper()
        reaction = text(sample.get("reaction_id"))
        scope = " / ".join(filter(None, (sample_id, injection, plate_id, well))) or f"sample #{index}"
        if not sample_id or not injection:
            issue(missing, scope, "sample_mapping", "补充样品 ID 和可唯一关联的进样 ID；无法确认样品身份。")
        if injection:
            if injection in seen_injections:
                issue(missing, scope, "duplicate_injection", "核对重复进样 ID 和本次采用的采集记录。")
            seen_injections.add(injection)
        if layout == "plate":
            match = re.fullmatch(r"([A-Z]+)0*([1-9][0-9]*)", well)
            if not (plate_id and match):
                issue(missing, scope, "plate_mapping", "补充板号及物理孔位（例如 Plate-01/A1）；暂停相应板级汇总。")
            else:
                slot = (plate_id, "".join(match.groups()))
                if slot in seen_slots:
                    issue(missing, scope, "duplicate_well", "核对同孔重复记录和正式进样，明确各自用途。")
                seen_slots.add(slot)
        if not data_file:
            issue(missing, scope, "data_file", "提供 RAW 目录或带轴和单位的导出文件；暂无法读谱。")
        else:
            path = base / data_file
            if not (path.is_file() or path.is_dir()):
                issue(missing, scope, "data_file", f"无法访问 {data_file}；核对路径或提供可读副本。")
            key = (path.resolve(), text(sample.get("record_key")))
            if key in seen_records:
                issue(missing, scope, "duplicate_source", "核对是否重复使用同一进样；合并导出应给出具体记录键。")
            seen_records.add(key)
        if not reaction:
            issue(missing, scope, "reaction_mapping", "说明该样品对应的反应及目标。")
        else:
            affected.setdefault(reaction, []).append(scope)

    for reaction_id, scopes in affected.items():
        reaction = reactions.get(reaction_id)
        scope = {"reaction": reaction_id, "samples": scopes}
        if not isinstance(reaction, dict):
            reaction = {}
        if not identified(reaction.get("product")):
            issue(missing, scope, "product_identity", "补充目标产物结构引用、分子式或 SMILES；目标归属暂待核对。")
        substrates = reaction.get("substrates")
        if not isinstance(substrates, list) or not substrates:
            issue(missing, scope, "substrates", "列出底物及其结构引用、分子式或 SMILES；底物证据和选择性受限。")
        else:
            for number, compound in enumerate(substrates, 1):
                if not identified(compound):
                    issue(missing, scope, f"substrate_{number}_identity", "补充该底物的结构引用、分子式或 SMILES。")
        standard = reaction.get("internal_standard")
        status = standard.get("status") if isinstance(standard, dict) else None
        if status == "none":
            issue(limits, scope, "internal_standard_not_used", "已注明未加内标；可复核独立峰，不计算内标响应比。")
        elif status != "used" or not (text(standard.get("name")) or identified(standard)):
            issue(missing, scope, "internal_standard", "说明实际内标身份及主内标，或明确未加；响应比暂留空。")

    return {"sample_records": len(samples), "missing": missing, "limitations": limits}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("The manifest must be a JSON object.")
        result = inspect(data, args.manifest.resolve().parent)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result["missing"]))


if __name__ == "__main__":
    raise SystemExit(main())
