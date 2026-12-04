"""Canonicalize explicit batch facts while retaining source records for the receipt."""

from copy import deepcopy
from decimal import Decimal
import json
import math
from pathlib import PureWindowsPath
import re

from batch_sources import FIELDS, sample_role


NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
AMOUNT_WITH_UNIT = re.compile(f"({NUMBER})\\s*([^\\d\\s].*)$")
HEADER = re.compile(r"(.+?)(?:\s*\(([^()]+)\)|_([^_ ]+))$")
WELL = re.compile(r"([A-Za-z]+)0*([1-9][0-9]*)$")
FACTORS = {
    "添加剂": "additive", "additive": "additive", "溶剂": "solvent", "solvent": "solvent",
    "碱": "base", "base": "base", "底物编号": "substrate_id", "substrate id": "substrate_id",
    "substrate_id": "substrate_id", "ph": "pH", "温度": "temperature", "反应温度": "temperature",
    "temperature": "temperature", "时间": "time", "反应时间": "time", "time": "time",
    "reaction time": "time", "添加量": "additive_amount", "additive amount": "additive_amount",
    "additive_amount": "additive_amount",
}
# Each quantity retains its dimension. A reagent mass or equivalents cannot stand in for a volume.
QUANTITIES = {
    "mg": ("mg", 1), "g": ("mg", 1000), "μg": ("mg", .001),
    "μL": ("μL", 1), "uL": ("μL", 1), "mL": ("μL", 1000), "L": ("μL", 1000000),
    "eq": ("eq", 1), "equiv": ("eq", 1), "mmol": ("mmol", 1), "mol": ("mmol", 1000),
    "μmol": ("mmol", .001),
}
SAMPLE_IDS = {"sample_id", "injection_id", "reaction_id", "method_id", "plate_id", "substrate_id"}
INHERITED = ("format", "functions", "mass_resolution")
ORIGIN = {"path", "profile", "data_file", "source_raw_relative_path", "source_workbook", "source_notes",
          "source_sheet", "source_row", "source_plate_cell", "role_source", "notes", "history", "provenance",
          "source_table", "source_file", "source_path", "source_directory", "history_notes",
          "sample_id_source", "source_cell", "role_note", "bottle",
          "layout_source", "processing_scope", "language", "comment", "comments"}
MEASUREMENTS = {
    "dilution_factor", "injection_volume_ul", "nominal_mz", "theoretical_mz", "mz_positive", "mz_negative",
    "theoretical_M_plus_H", "theoretical_M_minus_H", "offset_min", "amount_mg", "amount_mmol",
}


def json_key(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def identifier(value):
    if isinstance(value, str):
        return value.strip()
    if type(value) is int:
        return str(value)
    if type(value) is float and math.isfinite(value) and value.is_integer():
        return str(int(value))
    return value


def scalar(value):
    return value.strip() if isinstance(value, str) else value


def decimal_value(value):
    if type(value) in (int, float, str) and re.fullmatch(NUMBER, str(value).strip()):
        return Decimal(str(value).strip())
    return None


def json_number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def normalize_condition(key, value):
    """Return a canonical name/value only when the field or declared unit establishes its meaning."""
    key, value = key.strip(), scalar(value)
    header = key.replace("（", "(").replace("）", ")")
    base = FACTORS.get(header.casefold())
    unit = ""
    if base is None:
        match = HEADER.fullmatch(header)
        if match:
            name, parens, suffix = match.groups()
            base = FACTORS.get(name.strip().casefold(), name.strip())
            unit = (parens or suffix).strip()
    if base is None:
        base = key
    if base == "substrate_id" and not unit:
        return base, identifier(value)
    if base == "additive" and not unit and isinstance(value, str):
        if value.casefold() in {"无", "无添加剂", "不加添加剂", "no additive", "none"}:
            value = "none"
        return base, value
    if base == "pH" and not unit:
        number = decimal_value(value)
        return base, json_number(number) if number is not None else value
    if not unit and base in {"time", "temperature", "additive_amount"}:
        if isinstance(value, dict) and value.keys() == {"value", "unit"} and isinstance(value["unit"], str):
            unit, quantity = value["unit"].strip(), value["value"]
        elif isinstance(value, str) and (match := AMOUNT_WITH_UNIT.fullmatch(value)):
            quantity, unit = match.groups()
        else:
            return base, value
    else:
        quantity = value
    unit = unit.replace("µ", "μ").replace("℃", "°C")
    if unit and isinstance(quantity, str) and (match := AMOUNT_WITH_UNIT.fullmatch(quantity)):
        declared_unit = match[2].replace("µ", "μ").replace("℃", "°C")
        if declared_unit == unit or {unit, declared_unit} == {"C", "°C"}:
            quantity = match[1]
    number = decimal_value(quantity)
    if base == "temperature" and unit in {"C", "°C", "K"} and number is not None:
        return "temperature_C", json_number(number - Decimal("273.15") if unit == "K" else number)
    if base == "time" and unit in {"h", "hr", "hrs", "min", "s"} and number is not None:
        divisor = {"min": 60, "s": 3600}.get(unit, 1)
        return "time_h", json_number(number / divisor)
    if unit in QUANTITIES and number is not None:
        canonical, multiplier = QUANTITIES[unit]
        return f"{base} ({canonical})", json_number(number * Decimal(str(multiplier)))
    # A nonnumeric reading can carry an interval or a qualifier. Keep its original unit attached.
    return (key if unit else base), value


def put(record, field, value, scope, conflicts):
    if field in record and json_key(record[field]) != json_key(value):
        conflicts.append({"scope": scope, "item": field, "values": [record[field], value]})
    else:
        record[field] = value


def dimension(key):
    header = key.strip().replace("（", "(").replace("）", ")")
    if header.casefold() in FACTORS:
        return FACTORS[header.casefold()]
    match = HEADER.fullmatch(header)
    name = match[1].strip() if match else header
    return FACTORS.get(name.casefold())


def normalize_conditions(record, scope, conflicts):
    conditions = record.get("conditions", {})
    if not isinstance(conditions, dict):
        raise ValueError(f"{scope}: expected conditions to be an object of named factors and values.")
    values = {}
    def add(name, value):
        key, value = normalize_condition(name, value)
        put(values, key, value, scope, conflicts)
        unit_dimension = dimension(name)
        if unit_dimension not in ("temperature", "time", "additive_amount"):
            return
        if type(value) in (int, float) and (key in ("temperature_C", "time_h") or key.startswith("additive_amount (")):
            return
        quantity = value.get("value") if isinstance(value, dict) else value
        if decimal_value(quantity) is not None or isinstance(quantity, str) and re.match(NUMBER, quantity):
            unit = {"temperature": "°C / K", "time": "h / min / s",
                    "additive_amount": "mg / μL / mmol / eq"}[unit_dimension]
            conflicts.append({"scope": scope, "item": "condition_unit", "field": key, "value": value,
                              "action": f"请核对该条件的数值和单位（{unit}）。"})
    for name, value in conditions.items():
        add(name, value)
    for name in tuple(record):
        if name in ("conditions", "substrate_id"):
            continue
        key, _ = normalize_condition(name, record[name])
        if key in ("additive", "base", "solvent", "pH") or dimension(name) in ("temperature", "time", "additive_amount"):
            add(name, record[name])
            del record[name]
    if "substrate_id" in record or "substrate_id" in values:
        if "substrate_id" in record:
            put(values, "substrate_id", identifier(record["substrate_id"]), scope, conflicts)
        record["substrate_id"] = values["substrate_id"]
    if values or "conditions" in record:
        record["conditions"] = dict(sorted(values.items()))
    if isinstance(record.get("supplementary_conditions"), dict):
        extra = {}
        for name, value in record["supplementary_conditions"].items():
            key, value = normalize_condition(name, value)
            put(extra, key, value, scope, conflicts)
        record["supplementary_conditions"] = extra


def role_value(value):
    if not isinstance(value, str):
        return value
    known = sample_role(value)
    return value.strip() if known == "unknown" else known


def normalize_sample(raw, index, conflicts):
    sample = {}
    injection = next((v for k, v in raw.items() if FIELDS.get(k.strip().casefold()) == "injection_id"), None)
    scope = str(identifier(injection) or f"sample #{index}")
    for key, value in raw.items():
        field = FIELDS.get(key.strip().casefold(), key.strip())
        value = identifier(value) if field in SAMPLE_IDS else scalar(value)
        if field == "well" and isinstance(value, str) and (match := WELL.fullmatch(value)):
            value = match[1].upper() + match[2]
        if field == "role":
            value = role_value(value)
        put(sample, field, value, scope, conflicts)
    if "sample_type" in sample:
        role = role_value(sample["sample_type"])
        if sample_role(sample["sample_type"]) != "unknown" or "role" not in sample:
            put(sample, "role", role, scope, conflicts)
    normalize_conditions(sample, scope, conflicts)
    return sample


def clean_format(value):
    if isinstance(value, str):
        value = value.strip().lower()
        return "raw" if value == "waters_raw" else value
    return value


def normalize_batch(batch):
    """Normalize without changing the caller's document or supplying unspecified sample roles."""
    result = deepcopy(batch)
    conflicts = []
    if "reactions" in result and not isinstance(result["reactions"], dict):
        raise ValueError("Expected reactions to map reaction IDs to their records.")
    samples = [normalize_sample(s, i, conflicts) if isinstance(s, dict) else s
               for i, s in enumerate(result.get("samples", []), 1)]
    if "format" in result:
        result["format"] = clean_format(result["format"])
    for sample in samples:
        if isinstance(sample, dict) and "format" in sample:
            sample["format"] = clean_format(sample["format"])
    result["samples"] = sorted(samples, key=lambda s: str(s.get("injection_id", "")) if isinstance(s, dict) else "")
    if result.get("layout_source") == "directory_default" and any(
        isinstance(s, dict) and (s.get("plate_id") or s.get("well")) for s in samples
    ):
        result.update(layout="plate", layout_source="sample_plate_mapping")
    if isinstance(result.get("reactions"), dict):
        reactions = {}
        for key, reaction in result["reactions"].items():
            reaction_id = identifier(key)
            if isinstance(reaction, dict):
                normalize_conditions(reaction, reaction_id, conflicts)
            if reaction_id in reactions:
                conflicts.append({"scope": "reactions", "item": "duplicate_reaction_id", "reaction_id": reaction_id,
                                  "values": [reactions[reaction_id], reaction]})
            else:
                reactions[reaction_id] = reaction
        result["reactions"] = reactions
    return normalize_measurements(result), conflicts


def normalize_measurements(value):
    if isinstance(value, list):
        return [normalize_measurements(v) for v in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        number = decimal_value(item) if key in MEASUREMENTS else None
        if number is not None:
            result[key] = json_number(number)
        elif key in ("conditions", "supplementary_conditions"):
            result[key] = item
        else:
            result[key] = normalize_measurements(item)
    return result


def scientific_record(value):
    if isinstance(value, dict):
        return {k: scientific_record(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scientific_record(item) for item in value]
    if type(value) is float and value.is_integer():
        return int(value)
    return value


def remove_origin(record):
    for key in ORIGIN.intersection(record):
        del record[key]


def semantic_inputs(batch, tasks):
    """Project effective method facts; acquisition bytes and local paths are recorded separately."""
    normalized, conflicts = normalize_batch(batch)
    result = scientific_record(normalized)
    remove_origin(result)
    for key in (*INHERITED, "task", "_include_candidate_ions"):
        result.pop(key, None)
    result["tasks"] = sorted(set(tasks))
    if conflicts:
        result["conflicts"] = conflicts
    for key in ("targets", "reference_targets"):
        if isinstance(result.get(key), list):
            for row in result[key]:
                if isinstance(row, dict) and isinstance(row.get("reaction_ids"), list):
                    row["reaction_ids"] = sorted(row["reaction_ids"], key=json_key)
            result[key].sort(key=json_key)
    for sample, original in zip(result["samples"], normalized["samples"]):
        if not isinstance(sample, dict):
            continue
        remove_origin(sample)
        sample.setdefault("role", "reaction")
        label = sample.get("sample_type")
        if not (isinstance(label, str) and label.endswith("纯品") and label != "纯品"):
            sample.pop("sample_type", None)
        for key in INHERITED:
            if key not in sample and key in normalized:
                sample[key] = scientific_record(normalized[key])
        if not sample.get("format"):
            source = original.get("path") or original.get("data_file")
            if isinstance(source, str):
                fmt = {".csv": "trace_csv", ".raw": "raw"}.get(PureWindowsPath(source).suffix.lower())
                if fmt:
                    sample["format"] = fmt
        if isinstance(sample.get("reference_for"), list):
            sample["reference_for"].sort(key=json_key)
        context = result.get("reactions", {}).get(sample.get("reaction_id"), {})
        if isinstance(context, dict) and isinstance(context.get("conditions"), dict):
            sample["conditions"] = {**context["conditions"], **sample.get("conditions", {})}
            if "substrate_id" in sample["conditions"]:
                sample["substrate_id"] = sample["conditions"]["substrate_id"]
    referenced = {s.get("reaction_id") for s in result["samples"] if isinstance(s, dict)}
    for key, reaction in result.get("reactions", {}).items():
        if isinstance(reaction, dict):
            remove_origin(reaction)
            if key in referenced:
                reaction.pop("conditions", None)
                reaction.pop("substrate_id", None)
    for key in ("reactions", "targets", "reference_targets", "calibrations", "detection"):
        if result.get(key) in ({}, []):
            del result[key]
    for sample in result["samples"]:
        if isinstance(sample, dict):
            for key in ("conditions", "supplementary_conditions", "reference_for", "normalizers"):
                if sample.get(key) in ({}, []):
                    del sample[key]
            for key in ("plate_id", "well", "reaction_id", "substrate_id", "method_id"):
                if sample.get(key) in (None, ""):
                    sample.pop(key, None)
    result["samples"].sort(key=lambda s: (str(s.get("injection_id", "")) if isinstance(s, dict) else "", json_key(s)))
    return result
