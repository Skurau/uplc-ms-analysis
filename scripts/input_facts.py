"""Fill batch metadata from explicit, scoped statements in an analysis request."""

from collections import defaultdict
from copy import deepcopy
import math
import re

from batch_sources import ROLE_NAMES, ROLES
from normalize_inputs import normalize_condition


FIELDS = {
    "method_id": "method_id", "采集方法": "method_id", "方法编号": "method_id",
    "role": "role", "角色": "role",
    "sample_id": "sample_id", "样品编号": "sample_id",
    "substrate_id": "substrate_id", "底物编号": "substrate_id",
    "reaction_id": "reaction_id", "反应编号": "reaction_id",
}
SCOPE = re.compile(
    r'^(?:(?P<batch>本批(?:所有进样)?|全批|batch|all injections)|'
    r'(?:进样\s*|injection\s+)(?P<injection>"[^"]+"|[^\s:：]+?))'
    r'(?:\s*的\s*|\s*[:：]\s*|\s+|(?=采集方法|方法编号))(?P<assignment>.+)$', re.I)
UNCERTAIN = re.compile(r'可能|暂定|假设|猜测|若为|也许|待定|不确定|未知|待确认|未确认|未提供|未记录|没有记录|例如|举例|示例|'
                       r'不是|并非|并未|不要|或者|或是|是否|[?？<>]|'
                       r'\b(?:unknown|unverified|maybe|possibly|probably|perhaps|unsure|uncertain|assume|'
                       r'hypothetical|example|unless|not|or|tbd|todo|null|n/a)\b', re.I)
EXAMPLE_HEADER = re.compile(r'(?:示例|举例|例如|假设|以下仅供参考|example|for instance|hypothetical).*[:：]\s*$', re.I)
NUMBER = re.compile(r'-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?')
DIRECT_CONDITIONS = {"添加剂", "溶剂", "温度", "反应温度", "时间", "反应时间", "ph", "additive", "solvent",
                     "temperature", "temperature_c", "time", "time_h"}


def declared_condition(key, raw):
    """Validate an explicit condition before it can be used as a comparison value."""
    name, value = normalize_condition(key, raw)
    numeric = type(value) in (int, float) and math.isfinite(value)
    if isinstance(raw, dict) and not numeric:
        raise ValueError(f"Expected a quantity with a supported unit for {key}")
    if name in {"temperature_C", "time_h", "pH"} and not numeric:
        raise ValueError(f"Expected a numerical value for {key}")
    if name in {"temperature", "time", "additive_amount"} and (numeric or NUMBER.fullmatch(str(value))):
        raise ValueError(f"Missing unit for {key}")
    if name == "substrate_id" and not isinstance(value, str):
        raise ValueError("Expected a text substrate_id")
    return name, value


def declarations(prompt):
    """One scoped assignment per sentence; a condition name retains its units and spelling."""
    in_example = False
    for line in prompt.splitlines():
        if not line.strip():
            in_example = False
        if EXAMPLE_HEADER.search(line):
            in_example = True
        if in_example:
            continue
        for sentence in re.split(r'[。;；]|\.(?=\s|$)', line):
            quote = sentence.strip()
            scope = SCOPE.fullmatch(quote)
            if not scope or UNCERTAIN.search(quote):
                continue
            pair = re.fullmatch(r'(.+?)\s*(?:=|[:：]|为|是|\s+is\s+)\s*(.+)', scope['assignment'], re.I)
            if not pair:
                continue
            label, value = (v.strip() for v in pair.groups())
            field = FIELDS.get(label.casefold())
            if not field:
                condition = re.fullmatch(r'(?:conditions?|条件)\.([\w°℃%µμ()+/ -]{1,80})', label, re.I)
                if not condition and label.casefold() not in DIRECT_CONDITIONS:
                    continue
                key = condition[1].strip() if condition else label
                field = "conditions." + key
            if scope['batch'] and field != "method_id":
                continue
            quoted = len(value) >= 2 and value[0] == value[-1] == '"'
            if quoted:
                value = value[1:-1].strip()
            # Free prose or unfinished template fragments cannot become scientific metadata.
            if not value or value in {"-", "待填", "…"} or re.search(r'[，。；、？!！="<>【】]|\.{3}|或', value):
                continue
            if value.casefold() in {"无", "none", "na", "nan", "null"} and not field.startswith("conditions."):
                continue
            if not quoted and not re.fullmatch(r'[\w()+/.,%°℃µμ−-]+(?:\s+[%°℃a-zA-Zµμ]+)?', value):
                continue
            if field == "role":
                value = "reaction" if value == "反应样品" else ROLES.get(value, value.casefold())
                if value not in ROLE_NAMES:
                    continue
            elif field.startswith("conditions.") and not quoted and NUMBER.fullmatch(value):
                value = float(value) if re.search(r'[.eE]', value) else int(value)
                if isinstance(value, float) and not math.isfinite(value):
                    continue
            yield (None if scope['batch'] else scope['injection'].strip('"')), field, value, quote


def known_values(sample, reactions, field):
    """Include inherited values and alternate substrate locations used by condition comparisons."""
    reaction = reactions.get(sample.get("reaction_id"), {})
    reaction = reaction if isinstance(reaction, dict) else {}
    key = field.removeprefix("conditions.")
    if field == "substrate_id" or field.startswith("conditions."):
        for label, record in (("sample", sample), ("reaction", reaction)):
            conditions = record.get("conditions", {})
            if not isinstance(conditions, dict):
                yield label + ".conditions", conditions, conditions
            else:
                for raw_key, raw_value in conditions.items():
                    name, value = normalize_condition(raw_key, raw_value)
                    if key == name:
                        yield label + ".conditions." + raw_key, raw_value, value
            if key == "substrate_id" or key in {"reagents", "additives", "catalysts", "solvent"}:
                if key in record:
                    yield label + "." + key, record[key], record[key]
    elif field in sample:
        value = sample[field]
        if field == "sample_id" and sample.get("sample_id_source") == "filename":
            return
        if (field, value) != ("role", "unknown"):
            yield "sample." + field, value, value


def fill_prompt_facts(batch, prompt):
    """Return (manifest copy, accepted facts, conflicts). A disputed field keeps its input value."""
    filled = deepcopy(batch)
    samples = filled.get("samples", [])
    by_id = defaultdict(list)
    for index, sample in enumerate(samples):
        if isinstance(sample, dict) and isinstance(sample.get("injection_id"), str) and sample["injection_id"]:
            by_id[sample["injection_id"]].append(index)
    proposals = defaultdict(list)
    facts, conflicts = [], []
    for injection, field, value, quote in declarations(prompt or ""):
        if field.startswith("conditions."):
            try:
                key, value = declared_condition(field.removeprefix("conditions."), value)
            except ValueError as error:
                conflicts.append(dict(scope=injection, field=field, source="prompt", quote=quote, incoming=value,
                                      reason="invalid_condition", action=str(error)))
                continue
            field = "substrate_id" if key == "substrate_id" else "conditions." + key
        ids = [injection] if injection is not None else list(by_id)
        if injection is None and (not ids or sum(map(len, by_id.values())) != len(samples)):
            conflicts.append(dict(scope="batch", field=field, source="prompt", quote=quote, existing=None,
                                  incoming=value, reason="missing_injection_id"))
            continue
        for target in ids:
            evidence = dict(scope=target, field=field, source="prompt", quote=quote)
            indices = by_id.get(target, [])
            if len(indices) != 1:
                conflicts.append(dict(evidence, existing=target if indices else None, incoming=value,
                                      reason="ambiguous_injection" if indices else "unknown_injection"))
                continue
            proposals[indices[0], field].append(dict(evidence, value=value))

    # Resolve reaction IDs first so condition checks see the same inherited values in any prompt order.
    for index, field in sorted(proposals, key=lambda item: (item[1] != "reaction_id", item)):
        candidates = proposals[index, field]
        first = candidates[0]
        sample = samples[index]
        disputed = False
        records = known_values(sample, filled.get("reactions", {}), field)
        existing = [(source, raw, val) for source, raw, val in records
                    if source.endswith(".conditions") or val not in (None, "")]
        for fact in candidates:
            for src, raw, val in existing:
                if fact["value"] != val or isinstance(val, bool) != isinstance(fact["value"], bool):
                    conflicts.append(dict(fact, existing_source=src, existing=raw, incoming=fact["value"],
                                          reason="source_conflict"))
                    disputed = True
            if fact["value"] != first["value"]:
                conflicts.append(dict(fact, existing_source="prompt", existing_quote=first["quote"],
                                      existing=first["value"], incoming=fact["value"], reason="prompt_conflict"))
                disputed = True
        if disputed:
            continue
        if not existing:
            if field.startswith("conditions."):
                sample.setdefault("conditions", {})[field.removeprefix("conditions.")] = first["value"]
            else:
                sample[field] = first["value"]
                if field == "sample_id" and sample.get("sample_id_source") == "filename":
                    sample["sample_id_source"] = "prompt"
        facts.extend(dict(fact, status="confirmed" if existing else "filled") for fact in candidates)
    return filled, facts, conflicts
