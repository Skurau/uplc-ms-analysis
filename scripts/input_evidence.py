"""Merge source-attributed facts transcribed from the user's free-form materials."""
from collections import defaultdict
from copy import deepcopy
import math

from batch_sources import ROLE_NAMES, ROLES
from input_facts import declared_condition, known_values


SAMPLE_FIELDS = {"sample_id", "method_id", "role", "reaction_id", "substrate_id", "conditions",
                 "plate_id", "well", "reference_for", "reference_compound"}
REACTION_FIELDS = {"product", "substrates", "internal_standard", "conditions"}


def text(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def compound_values(record):
    if not isinstance(record, dict) or not record:
        raise ValueError("Expected a nonempty compound object")
    for key, value in record.items():
        if key == "candidates":
            if not isinstance(value, list) or not value or any("candidates" in c for c in value if isinstance(c, dict)):
                raise ValueError("Expected a list of explicit candidate compounds")
            for candidate in value:
                compound_values(candidate)
        elif key in {"mz_positive", "mz_negative", "theoretical_M_plus_H", "theoretical_M_minus_H"}:
            if not number(value) or value <= 0:
                raise ValueError(f"Expected positive numeric {key}")
        elif key not in {"compound_id", "name", "formula", "smiles", "structure_ref", "role", "status"} or not text(value):
            raise ValueError(f"Invalid compound field or value: {key}")
    if "status" in record and record["status"] not in {"used", "none"}:
        raise ValueError("Invalid internal-standard status")


def fields(values, scope_type):
    allowed = SAMPLE_FIELDS if scope_type == "injection_id" else REACTION_FIELDS
    if not isinstance(values, dict) or not values or set(values) - allowed:
        raise ValueError("Expected a nonempty values object with supported fields")
    for key, value in values.items():
        if key == "conditions":
            if not isinstance(value, dict) or not value:
                raise ValueError("Expected an object with explicit conditions")
            for name, raw in value.items():
                tagged = (isinstance(raw, dict) and set(raw) == {"value", "unit"}
                          and text(raw["unit"]) and (number(raw["value"]) or text(raw["value"])))
                if not text(name) or not (text(raw) or number(raw) or isinstance(raw, bool) or tagged):
                    raise ValueError(f"Invalid condition name or value: {name}")
                canonical, converted = declared_condition(name, raw)
                path = (canonical,) if canonical == "substrate_id" and scope_type == "injection_id" else (key, canonical)
                yield path, converted
            continue
        if key in {"product", "internal_standard", "reference_compound"}:
            compound_values(value)
            for member, child in value.items():
                yield (key, member), child
            continue
        if key == "substrates":
            if not isinstance(value, list) or not value:
                raise ValueError("Expected a nonempty list of substrates")
            for substrate in value:
                compound_values(substrate)
        elif key == "reference_for":
            if not isinstance(value, list) or not value:
                raise ValueError("Expected a nonempty list of reference targets")
            for spec in value:
                if (not isinstance(spec, dict) or not text(spec.get("target_id"))
                        or spec.get("component") not in ("product", "internal_standard")
                        or set(spec) - {"target_id", "component", "uv_window_min"}):
                    raise ValueError("Invalid reference target or component")
                if "uv_window_min" in spec:
                    window = spec["uv_window_min"]
                    if not isinstance(window, list) or len(window) != 2 or not all(map(number, window)) or window[0] >= window[1]:
                        raise ValueError("Invalid reference time window")
        elif not text(value):
            raise ValueError(f"Expected a text value for {key}")
        else:
            value = value.strip()
            if key == "role":
                value = "reaction" if value == "反应样品" else ROLES.get(value, value.casefold())
                if value not in ROLE_NAMES:
                    raise ValueError("Unknown sample role")
        yield (key,), value


def present_values(target, reactions, path, kind):
    field = ".".join(path)
    if kind == "injection_id" and (len(path) == 1 or path[0] == "conditions"):
        yield from known_values(target, reactions, field)
    elif path[0] == "conditions":
        # Treat a reaction's own condition fields exactly like an injection's direct fields.
        yield from known_values(target, {}, field)
    elif len(path) == 1 and field in target:
        yield field, target[field], target[field]
    elif len(path) == 2:
        if path[0] not in target:
            return
        parent = target[path[0]]
        if not isinstance(parent, dict):
            yield path[0], parent, parent
        elif path[1] in parent:
            yield field, parent[path[1]], parent[path[1]]


def merge_evidence(batch, entries, prior_facts=()):
    """Only existing injections and their referenced reactions can receive supplemental facts."""
    batch = deepcopy(batch)
    facts, conflicts = [], []
    declarations = defaultdict(list)
    if not isinstance(entries, list):
        raise ValueError("Supplemental evidence must be a JSON list")
    for item in entries:
        if not isinstance(item, dict) or not all(text(item.get(k)) for k in ("source", "quote")):
            raise ValueError("Each supplemental declaration requires a source and its original quote")
        if ("injection_id" in item) == ("reaction_id" in item):
            raise ValueError("Declare one injection_id or reaction_id")
        kind = "injection_id" if "injection_id" in item else "reaction_id"
        key = item[kind]
        if not text(key):
            raise ValueError(f"Invalid {kind} in supplemental input")
        origin = dict(scope=key, scope_type=kind, source=item["source"], quote=item["quote"])
        try:
            for path, value in fields(item.get("values"), kind):
                declarations[kind, key, path].append(dict(origin, field=".".join(path), value=value))
        except ValueError as err:
            raise ValueError(f"{origin['source']} ({key}): {err}") from err

    samples = [sample for sample in batch.get("samples", []) if isinstance(sample, dict)]
    reactions = batch.get("reactions", {})
    if not isinstance(reactions, dict):
        raise ValueError("Expected a reactions object in the input manifest")
    provenance = {(f.get("scope_type", "injection_id"), f["scope"], f["field"]): f for f in prior_facts}

    # Resolve links, then reaction facts, then individual fields that can inherit the reaction facts.
    def phase(key):
        kind, ident, path = key
        return (0 if kind == "injection_id" and path == ("reaction_id",) else
                1 if kind == "reaction_id" else 2), ident, path

    for kind, key, path in sorted(declarations, key=phase):
        candidates = declarations[kind, key, path]
        record = candidates[0]
        value, field = record["value"], record["field"]
        matches = [s for s in samples if s.get(kind) == key]
        if not matches or (kind == "injection_id" and len(matches) != 1):
            conflicts.extend(dict(f, existing=None, incoming=f["value"], reason="unresolved_scope") for f in candidates)
            continue
        target = matches[0] if kind == "injection_id" else reactions.get(key, {})
        if not isinstance(target, dict):
            raise ValueError(f"Invalid reaction object: {key}")
        previous = list(present_values(target, reactions, path, kind))
        if kind == "reaction_id" and path[0] == "conditions":
            for sample in matches:
                for location, raw, normalized in known_values(sample, {}, field):
                    previous.append(("injection:" + str(sample.get("injection_id")) + "/" + location, raw, normalized))
        start = len(conflicts)
        for fact in candidates:
            incoming = fact["value"]
            if incoming != value or isinstance(incoming, bool) != isinstance(value, bool):
                conflicts.append(dict(fact, existing_source=record["source"], existing_quote=record["quote"],
                                      existing=value, incoming=incoming, reason="evidence_conflict"))
            for location, raw, normalized in previous:
                if normalized in (None, "") and not (location.endswith(".conditions") or location == path[0] and len(path) == 2):
                    continue
                if incoming == normalized and isinstance(incoming, bool) == isinstance(normalized, bool):
                    continue
                source_kind, source_id = kind, key
                if kind == "injection_id" and location.startswith("reaction."):
                    source_kind, source_id = "reaction_id", target.get("reaction_id")
                elif location.startswith("injection:"):
                    source_kind, source_id = "injection_id", location.split("/", 1)[0][10:]
                prior = provenance.get((source_kind, source_id, field), {})
                conflicts.append(dict(fact, existing_source=prior.get("source", location), existing_quote=prior.get("quote"),
                                      existing=raw, incoming=incoming, reason="source_conflict"))
        if len(conflicts) != start:
            continue
        if kind == "reaction_id":
            batch.setdefault("reactions", reactions)[key] = target
        # Matching inherited facts need no duplicate override in the sample.
        direct = [r for r in previous if not r[0].startswith("injection:") and r[2] not in (None, "")]
        if not direct:
            parent = target if len(path) == 1 else target.setdefault(path[0], {})
            parent[path[-1]] = deepcopy(value)
            if path == ("sample_id",) and target.get("sample_id_source") == "filename":
                target["sample_id_source"] = "evidence"
        provenance[kind, key, field] = record
        facts.extend(dict(f, status="confirmed" if direct else "filled") for f in candidates)
    return batch, facts, conflicts
