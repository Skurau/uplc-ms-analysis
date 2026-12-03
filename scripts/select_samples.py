"""Select representative reaction samples for an explicitly requested NMR panel."""

import json
from fractions import Fraction
import re
import unicodedata

from track_features import number, sample_conditions


def count_value(token):
    if token.isdecimal():
        return int(token)
    digits = "零一二三四五六七八九"
    token = token.replace("两", "二")
    if token in digits and len(token) == 1:
        return digits.index(token)
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", token):
        tens, ones = token.split("十")
        return (digits.index(tens) if tens else 1) * 10 + (digits.index(ones) if ones else 0)
    for marker, multiplier in (("千", 1000), ("百", 100)):
        if marker in token:
            high, _, low = token.partition(marker)
            if len(high) != 1 or high not in digits[1:]:
                return None
            if not low:
                return digits.index(high) * multiplier
            value = count_value(low.removeprefix("零"))
            if value and value < multiplier and (low.startswith("零") or value >= multiplier // 10):
                return digits.index(high) * multiplier + value
            return None
    return None


def selection_count(prompt):
    text = unicodedata.normalize("NFKC", prompt).casefold()
    action = r"(?<!候)(?<!备)(?<!筛)(?<!入)选|挑|推荐|遴选|select|recommend|choose|pick|nominate"
    nmr = r"核磁|\bnmr\b|\bqnmr\b"
    if not re.search(nmr, text) or not re.search(action, text):
        return "not_requested", None
    negative = r"(?:不要|不用|无需|不必|不需|不做|不进行|不(?=推荐|选|挑)|取消|不再|跳过|暂缓|暂不|do not|don't|no need|without|skip)"
    if re.search(negative + r"[^,，。;；\n]{0,12}(?:" + action + "|" + nmr + ")", text):
        return "not_requested", None
    numeral = r"[0-9]+|[零一二两三四五六七八九十百千]+"
    unit = r"管|份|个(?:样品)?|个代表样|支|samples?\b|tubes?\b"
    clauses = [c for c in re.split(r"[,，。;；\n]", text) if re.search(action, c)]
    counts = []
    for clause in clauses:
        phrase = clause[re.search(action, clause).start():]
        if re.search(r"(?:[0-9一二两三四五六七八九十])\s*(?:管|份|个|支)?\s*(?:至|到|[-~–]|or|或|to)\s*(?:[0-9一二两三四五六七八九十])", phrase):
            return "needs_count", None
        counts.extend(count_value(m[1]) for m in re.finditer(
            rf"(?<![.\d])({numeral})\s*(?:representative\s+)?(?:{unit})", phrase))
    if not counts or len(set(counts)) != 1 or not counts[0]:
        return "needs_count", None
    return "requested", counts[0]


def select_samples(prompt, batch, screening):
    status, count = selection_count(prompt)
    result = {"status": status, "requested_count": count, "basis": "none", "selected": [], "limitations": []}
    if status != "requested":
        return result
    raw = {s["injection_id"]: s for s in batch["samples"] if s.get("role", "reaction") == "reaction"
           and s.get("sample_id")}
    responses = {key: {} for key in raw}
    pairs = []
    for target in screening.get("targets", []):
        if target.get("status") != "screened":
            continue
        key = (target["method_id"], target["target_id"])
        for r in target["rows"]:
            value = r.get("response")
            if r["injection_id"] in raw and r["status"] == "screening_response" and number(value) and value > 0:
                responses[r["injection_id"]][key] = value
        for pair in target["pairs"]:
            a, b = sorted([pair["left_injection_id"], pair["right_injection_id"]])
            if key in responses.get(a, {}) and key in responses.get(b, {}):
                lo, hi = sorted((responses[a][key], responses[b][key]))
                if hi > lo:
                    change = Fraction(hi) / Fraction(lo)
                    pairs.append((key, pair["factor"], a, b, change))

    # Repeated injections of the same tube compete on available target evidence, then ID.
    samples = {}
    tubes = set()
    for k in sorted(raw, key=lambda i: (-len(responses[i]), i)):
        s = raw[k]
        tube = (s["plate_id"], s["well"]) if s.get("plate_id") and s.get("well") else (s["sample_id"],)
        if tube not in tubes:
            tubes.add(tube)
            samples[k] = s
    levels = {k: {(factor, json.dumps(v, sort_keys=True, ensure_ascii=False, allow_nan=False))
                  for factor, v in sample_conditions(s, batch.get("reactions", {})).items() if v is not None and v != ""}
              for k, s in samples.items()}
    chosen, used_levels, used_targets, used_factors = set(), set(), set(), set()

    def add(k, reason, **evidence):
        s = samples[k]
        result["selected"].append({**{f: s[f] for f in ("sample_id", "injection_id", "plate_id", "well") if f in s},
                                   "reason": reason, **evidence})
        chosen.add(k)
        used_levels.update(levels[k])
        used_targets.update(responses[k])

    observed = {}
    for k in samples:
        for target, value in responses[k].items():
            observed.setdefault(target, set()).add(value)
    positions = {target: {value: Fraction(i, max(1, len(group) - 1)) for i, value in enumerate(sorted(group))}
                 for target, group in observed.items()}
    while len(chosen) < count:
        options = []
        for target, factor, a, b, change in pairs:
            if a not in samples or b not in samples or (target, factor) in used_factors:
                continue
            remaining = {a, b} - chosen
            if 0 < len(remaining) <= count - len(chosen):
                gain = len((levels[a] | levels[b]) - used_levels)
                options.append((target in used_targets, -change, -gain, a, b, target, factor))
        if not options:
            break
        _, _, _, a, b, target, factor = min(options)
        used_factors.add((target, factor))
        for k, partner in ((a, b), (b, a)):
            if k not in chosen:
                add(k, "matched_condition_pair", target_id=target[1], method_id=target[0], factor=factor,
                    partner_injection_id=partner, response=responses[k][target],
                    partner_response=responses[partner][target])

    while len(chosen) < count:
        options = []
        for k in sorted(samples.keys() - chosen):
            for target, value in responses[k].items():
                pos = positions[target][value]
                previous = [positions[target][responses[j][target]] for j in chosen if target in responses[j]]
                distance = (min(abs(pos - earlier) for earlier in previous) if previous else
                            abs(pos - Fraction(1, 2)) if len(positions[target]) > 1 else 0)
                options.append((target in used_targets, -distance, -len(levels[k] - used_levels), k, target))
        if not options:
            break
        _, _, _, k, target = min(options)
        add(k, "response_range", target_id=target[1], method_id=target[0], response=responses[k][target])
    has_response = bool(chosen)
    while len(chosen) < count:
        options = []
        for k in sorted(samples.keys() - chosen):
            if levels[k] and all(levels[k] != levels[j] for j in chosen):
                distance = min((len(levels[k] ^ levels[j]) for j in chosen), default=0)
                options.append((-len(levels[k] - used_levels), -distance, k))
        if not options:
            break
        _, _, k = min(options)
        add(k, "condition_design_for_nmr_identification")
    result["basis"] = "target_response_and_design" if has_response else "condition_design_only" if chosen else "none"
    if any(row["reason"] == "condition_design_for_nmr_identification" for row in result["selected"]):
        result["limitations"].append("Condition-design selections support NMR identification; target amounts are unresolved.")
    result["status"] = "selected" if len(chosen) == count else "insufficient_samples"
    return result
