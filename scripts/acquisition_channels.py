"""Select reproducible screening channels from the registered acquisition."""
import csv
import json
import math
import re
from pathlib import Path

import numpy as np

from batch_sources import dac_source
from extract_features import profile_scans


PDA_PANEL_NM = (210, 220, 254, 270, 280, 300, 320, 360)
MS_PANEL_SIZE = 3


def registered_ions(batch, sample, polarity):
    targets = list(batch.get("targets", []))
    reaction = batch.get("reactions", {}).get(sample.get("reaction_id"), {})
    targets.extend(reaction.get(k) for k in ("product", "internal_standard"))
    masses = set()
    for target in targets:
        if not isinstance(target, dict) or target.get("nominal_mz") is None:
            continue
        if target.get("method_id") not in (None, sample.get("method_id")):
            continue
        if target.get("reaction_id") not in (None, sample.get("reaction_id")):
            continue
        if target.get("polarity") not in (None, polarity):
            continue
        mass = float(target["nominal_mz"])
        if not math.isfinite(mass) or not mass.is_integer() or not 1 <= mass <= 100000:
            raise ValueError("registered nominal_mz must be a positive integer <= 100000")
        masses.add(int(mass))
    return sorted(masses)


def representative_ions(scans):
    """Only bins sampled at least twice can have an observed intensity range."""
    low, high = {}, {}
    for axis, signal in scans:
        bins = np.floor(axis.astype(float) + .5).astype(int)
        if not len(bins) or bins.min() < 0 or bins.max() > 100000:
            raise ValueError("invalid nominal mass axis")
        unique = np.unique(bins)
        total = np.bincount(bins, weights=signal)
        for mass in unique:
            value = total[mass]
            low[mass] = min(low.get(mass, value), value)
            high[mass] = max(high.get(mass, value), value)
    eligible = [m for m in low if m >= 1 and high[m] > low[m]]
    return sorted(int(m) for m in sorted(eligible, key=lambda m: (-(high[m] - low[m]), m))[:MS_PANEL_SIZE])


def auto_functions(metadata: Path, profile: Path | None, batch, sample):
    explicit = sample.get("functions", batch.get("functions"))
    if explicit is not None:
        return explicit, []
    doc = json.loads(Path(metadata).read_text(encoding="utf-8-sig"))
    if profile is None:
        source = dac_source(doc)
        return (source["functions"] if source else []), ["Only numeric channels in the supplied export were screened."]
    profile = Path(profile)
    sidecar = profile.with_suffix(profile.suffix + ".csv")
    flags = {}
    if sidecar.is_file():
        with sidecar.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                flags.setdefault(int(row["function"]), {})[int(row["scan"])] = int(row["continuum"])
    metadata_by_fn = {int(fn["function"]): fn for fn in doc["functions"]}
    resolution = sample.get("mass_resolution", batch.get("mass_resolution", doc.get("mass_resolution")))
    instrument = str(doc.get("instrument") or doc.get("instrument_model") or "")
    low_resolution = (str(resolution).lower() in {"unit", "nominal", "low"} or
                      bool(re.search(r"\b(SQD[ -]?2|SQ Detector 2|ACQUITY QDa)\b", instrument, re.I)))
    uv_axes, ms_scans, requested, mz_ranges = {}, {}, {}, {}
    reasons = []
    for f, fn in metadata_by_fn.items():
        typ = fn["type"].casefold()
        if typ == "diode array":
            uv_axes[f] = None
        elif typ == "scan":
            polarity = fn.get("polarity", "unknown")
            registered = registered_ions(batch, sample, polarity)
            status = flags.get(f, {})
            verified = fn["scans"] > 0 and set(status) == set(range(1, fn["scans"] + 1)) and all(v == 1 for v in status.values())
            if verified and (low_resolution or registered):
                requested[f] = registered
                ms_scans[f] = []
            else:
                reasons.append(f"F{f}: nominal screening lacks verified profile scans or a nominal-resolution/registered-ion basis.")
        else:
            reasons.append(f"F{f}: {fn['type']} has no automatic full-scan screening rule.")
    for f, scan, rt, axis, signal in profile_scans(profile, doc, set(uv_axes) | set(ms_scans)):
        if f in uv_axes:
            if uv_axes[f] is None:
                uv_axes[f] = axis
        else:
            if len(axis):
                low, high = mz_ranges.get(f, (math.inf, -math.inf))
                mz_ranges[f] = min(low, float(axis[0])), max(high, float(axis[-1]))
            if not requested[f]:
                ms_scans[f].append((axis, signal))
    chosen = []
    for f, axis in uv_axes.items():
        if axis is None or len(axis) == 0:
            reasons.append(f"F{f}: empty PDA acquisition axis.")
            continue
        lo, hi = float(axis[0]), float(axis[-1])
        wavelengths = sorted({max(lo, min(hi, nm)) for nm in PDA_PANEL_NM if lo - .5 <= nm <= hi + .5})
        if not wavelengths:
            wavelengths = [float(axis[len(axis) // 2])]
        chosen.append({"function": f, "detector": "UV", "wavelengths_nm": wavelengths,
                       "intensity_unit": metadata_by_fn[f].get("intensity_unit") or "native DAC PDA response"})
        reasons.append(f"F{f}: representative PDA panel {wavelengths} nm within acquired {lo:g}..{hi:g} nm.")
    for f, scans in ms_scans.items():
        masses = requested[f] or representative_ions(scans)
        if masses:
            fn = metadata_by_fn[f]
            polarity = fn.get("polarity")
            chosen.append({"function": f, "detector": "MS", "polarity": polarity if polarity in {"+", "-"} else "unknown",
                           "masses": masses, "intensity_unit": fn.get("intensity_unit") or "native DAC MS intensity"})
        span = mz_ranges.get(f)
        observed_range = f" Acquired m/z {span[0]:g}..{span[1]:g}." if span else ""
        if requested[f]:
            reasons.append(f"F{f}: registered nominal ions {masses}." + observed_range)
        else:
            reasons.append(f"F{f}: per-injection representative nominal ions {masses}, up to {MS_PANEL_SIZE} by "
                           "descending between-scan intensity range, ties by lower m/z. Other ions were not peak-screened." + observed_range)
    return sorted(chosen, key=lambda item: item["function"]), reasons
