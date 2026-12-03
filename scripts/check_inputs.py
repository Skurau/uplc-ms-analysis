"""Check a UPLC-MS manifest and report which conclusions its inputs support."""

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


def waters_dac_notice():
    try:
        import winreg
    except ImportError:
        return "Waters DAC 需要 Windows；当前环境无法调用此 COM 接口。"

    key = r"DACFunctionInfo.DACFunctionInfo\CLSID"
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key, 0, winreg.KEY_READ | view) as handle:
                if winreg.QueryValueEx(handle, "")[0]:
                    return "已检测到 Waters DAC 的注册记录，请用相应位数的读取器试读一针。"
        except OSError:
            continue
    return "未检测到可核实的 Waters DAC 注册记录。"


def inspect(manifest, base):
    missing = []
    limits = []
    samples = manifest.get("samples")
    samples = samples if isinstance(samples, list) else []
    reactions = manifest.get("reactions")
    reactions = reactions if isinstance(reactions, dict) else {}
    task = manifest.get("task")
    if task is None or (isinstance(task, str) and not task.strip()):
        linked = {text(s.get("reaction_id")) for s in samples if isinstance(s, dict)} - {""}
        relevant = (reactions.get(key) for key in linked) if linked else reactions.values()
        if not any(isinstance(r, dict) and identified(r.get("product")) for r in relevant):
            question = ("你想用这批数据回答什么问题？是比较已知产物的响应或收率，"
                        "追踪哪些未知峰随条件变化，还是推测未知峰的结构、挑选分离样品？"
                        "也可以直接描述你的目的。")
            return {"status": "needs_clarification", "sample_records": len(samples),
                    "missing": [{"scope": "batch", "item": "task", "action": question}],
                    "limitations": [], "eligible_injections": []}
        task = "known_target"
    if task not in ("known_target", "feature_tracking", "structure_hypothesis"):
        raise ValueError("task must be known_target, feature_tracking or structure_hypothesis")
    discovery = task != "known_target"

    def issue(findings, scope, item, action):
        findings.append({"scope": scope, "item": item, "action": action})

    layout = manifest.get("layout")
    if layout not in ("plate", "individual"):
        issue(missing, "batch", "layout", "说明按孔板还是按独立样品分析。")
    if not samples:
        issue(missing, "batch", "sample_mapping", "提供采集文件或进样 ID 与样品的对应关系；孔板另需板号和孔位。")

    seen_injections = set()
    affected = {}
    acquisition_ids = []
    conflicted_ids = set()
    source_owners = {}
    slot_owners = {}
    reader_scopes = {}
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
        role = sample.get("role", "reaction")
        scope = " / ".join(filter(None, (sample_id, injection, plate_id, well))) or f"sample #{index}"
        before = len(missing)
        if role not in ("reaction", "blank", "reagent_blank", "substrate_blank", "standard", "qc"):
            issue(missing, scope, "role", "核对该进样是反应样品、空白、标准品还是质控。")
        if not sample_id or not injection:
            issue(missing, scope, "sample_mapping", "补充样品 ID 和可唯一关联的进样 ID；无法确认样品身份。")
        if injection:
            if injection in seen_injections:
                issue(missing, scope, "duplicate_injection", "核对重复进样 ID 和本次采用的采集记录。")
                conflicted_ids.add(injection)
            seen_injections.add(injection)
        if layout == "plate" and (role == "reaction" or plate_id or well):
            match = re.fullmatch(r"([A-Z]+)0*([1-9][0-9]*)", well)
            if not (plate_id and match):
                issue(missing, scope, "plate_mapping", "补充板号及物理孔位（例如 Plate-01/A1）；暂停相应板级汇总。")
            else:
                slot = (plate_id, "".join(match.groups()))
                if slot in slot_owners:
                    issue(missing, scope, "duplicate_well", "核对同孔重复记录和正式进样，明确各自用途。")
                    conflicted_ids.update((injection, slot_owners[slot]))
                slot_owners[slot] = injection
        if not data_file:
            issue(missing, scope, "data_file", "提供 RAW 目录或带轴和单位的导出文件；暂无法读谱。")
        else:
            path = base / data_file
            export = text(sample.get("path"))
            numeric_input = base / export if export else path
            sample_scope = {"sample_numbers": [index]}
            if not (path.is_file() or path.is_dir()):
                if export and numeric_input.is_file():
                    issue(limits, sample_scope, "source_offline", "使用已登记的数值导出；原始采集文件当前无法在本机复核。")
                else:
                    issue(missing, sample_scope, "data_file", "无法访问采集文件，请核对 data_file 或提供可读副本。")
            if export and not numeric_input.is_file():
                issue(missing, sample_scope, "export_path", "无法访问指定的数值导出文件，请核对 path 或重新导出。")
                numeric_input = path
            if discovery and sample.get("format", manifest.get("format")) == "dac" and "profile" in sample:
                profile = text(sample.get("profile"))
                if not profile or not (base / profile).is_file():
                    issue(missing, sample_scope, "profile", "核对清单中声明的全扫描数值导出文件。")
            suffix = numeric_input.suffix.lower()
            if numeric_input.exists() and suffix in (".raw", ".d", ".wiff", ".wiff2"):
                kind = "waters" if suffix == ".raw" and numeric_input.is_dir() else "vendor"
                reader_scopes.setdefault(kind, []).append(index)
            key = (path.resolve(), text(sample.get("record_key")))
            if key in source_owners:
                issue(missing, scope, "duplicate_source", "核对是否重复使用同一进样；合并导出应给出具体记录键。")
                conflicted_ids.update((injection, source_owners[key]))
            source_owners[key] = injection
        if discovery:
            if len(missing) == before:
                acquisition_ids.append(injection)
            if not text(sample.get("method_id")):
                issue(limits, scope, "method_id", "可清点单针峰；跨针匹配前须核对采集方法。")
            if role == "reaction":
                context = reactions.get(reaction)
                reaction_conditions = context.get("conditions") if isinstance(context, dict) else None
                if not any(isinstance(v, dict) and v for v in (sample.get("conditions"), reaction_conditions)):
                    issue(limits, scope, "conditions", "保留逐峰观测；该针的条件比较待补条件及单位。")
                if task == "structure_hypothesis":
                    substrates = context.get("substrates") if isinstance(context, dict) else None
                    if not isinstance(substrates, list) or not substrates or not all(
                        identified(compound) for compound in substrates
                    ):
                        issue(limits, scope, "substrates", "可追踪未知峰；补反应物后再提出反应来源的结构假说。")
            continue
        if role in ("blank", "reagent_blank", "substrate_blank", "standard", "qc"):
            continue
        if not reaction:
            issue(missing, scope, "reaction_mapping", "说明该样品对应的反应及目标。")
        else:
            affected.setdefault(reaction, []).append(scope)

    for kind, scopes in reader_scopes.items():
        if kind == "waters":
            notice = waters_dac_notice() + " 若为 Waters RAW，请用 MassLynx/DAC 或兼容读取器导出。"
        else:
            notice = "该厂商原始格式需要与仪器和文件版本相符的读取软件或 SDK。"
        issue(limits, {"sample_numbers": scopes}, "vendor_reader",
              notice + " 若缺少可用读取器，可在仪器工作站导出带时间轴、通道、强度及单位的数值数据后继续。")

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

    result = {"sample_records": len(samples), "missing": missing, "limitations": limits}
    if discovery:
        result["task"] = task
        eligible = [i for i in acquisition_ids if i not in conflicted_ids]
        result["eligible_injections"] = eligible if layout in ("plate", "individual") else []
    return result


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
