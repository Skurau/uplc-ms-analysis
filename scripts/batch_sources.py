"""Load a manifest, or discover a batch from one explicitly supplied input directory."""

import csv
import json
import math
from pathlib import Path, PureWindowsPath
import re
import stat

from plate_sources import explicit_standards, grid_mapping


TRACE_COLUMNS = {"channel_id", "detector", "rt_min", "intensity"}
MANIFEST_NAMES = {"batch", "manifest", "input_manifest", "sample_manifest", "tracking_manifest"}
FIELDS = {
    "样品编号": "sample_id", "样品id": "sample_id", "raw 文件名": "data_file",
    "raw文件名": "data_file", "数据文件": "data_file", "进样编号": "injection_id",
    "样品类型": "sample_type", "反应板": "plate_id", "反应孔位": "well",
    "仪器进样位": "bottle", "板位表原单元格": "source_plate_cell",
    "无添加剂参照": "no_additive_comparator", "反应编号": "reaction_id",
    "方法编号": "method_id", "角色": "role",
}
FIELDS.update({key: key for key in (*FIELDS.values(), "reference_id")})
ROLES = {"主筛反应": "reaction", "参照反应": "reaction", "反应": "reaction",
         "空白": "blank", "底物空白": "substrate_blank", "试剂空白": "reagent_blank",
         "标准品": "standard", "质控": "qc"}
ROLE_NAMES = {"reaction", "blank", "substrate_blank", "reagent_blank", "standard", "qc"}
REPORT_NAME = re.compile(r"result|report|evidence|analysis|history|archive|output|replay|reproduc|"
                         r"selection|selected|decision_lock|preflight|paired_effects|saturation|"
                         r"source_hash|verification|验收|历史|归档|复算|结果|报告|交付", re.I)
MAPPING_NAME = re.compile(r"condition|sample|mapping|manifest|plate|条件|样品|板位|清单|映射", re.I)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def check_source(path, allowed):
    if not path.resolve().is_relative_to(allowed):
        raise ValueError(f"Input outside the supplied directory: {path}")


def check_raw_contents(path):
    # A vendor reader may follow links inside a declared acquisition.
    pending = [path] if path.is_dir() else []
    while pending:
        for member in pending.pop().iterdir():
            attrs = member.lstat()
            if stat.S_ISLNK(attrs.st_mode) or getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Linked RAW component requires an independent input copy: {member}")
            if stat.S_ISDIR(attrs.st_mode):
                pending.append(member)


def checked_manifest(document, base, allowed):
    for sample in document["samples"]:
        if not isinstance(sample, dict):
            continue
        for key in ("data_file", "path", "profile"):
            value = sample.get(key)
            if isinstance(value, str) and value:
                path = base / value
                check_source(path, allowed)
                if path.suffix.lower() == ".raw":
                    check_raw_contents(path)
                if key == "profile":
                    check_source(path.with_suffix(path.suffix + ".csv"), allowed)
    return document, base


def derived_equivalents(rows, notes):
    fixed_scale = any(re.search(r"均使用底物.{1,90}?\d+(?:\.\d+)?\s*mmol", note) for note in notes)
    if not fixed_scale:
        return set()
    reaction_rows = [row.get("conditions", {}) for row in rows if row.get("role") == "reaction"]
    if not reaction_rows:
        return set()
    derived = set()
    for key in reaction_rows[0]:
        mass = key[:-5] + " (mg)"
        if not key.endswith(" (eq)") or not all(key in r and mass in r for r in reaction_rows):
            continue
        pairs = {(r[mass], r[key]) for r in reaction_rows}
        if len(pairs) == len({m for m, _ in pairs}) == len({n for _, n in pairs}):
            derived.add(key)
    return derived


def sample_role(label):
    label = str(label).strip().casefold()
    if label in ROLE_NAMES:
        return label
    return "standard" if label.endswith("纯品") else ROLES.get(label, "unknown")


def worksheet_mapping(path):
    from openpyxl import load_workbook

    tables = []
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in book:
            notes = []
            rows = enumerate(sheet.values, 1)
            for row_no, values in rows:
                titles = [str(v).strip() if v is not None else "" for v in values]
                keys = [FIELDS.get(title.casefold()) for title in titles]
                if "sample_id" in keys and "data_file" in keys:
                    break
                notes.extend(title for title in titles if title)
            else:
                continue
            headers = [key or title for key, title in zip(keys, titles) if title]
            if len(headers) != len(set(headers)):
                raise ValueError(f"Duplicate mapping columns in {path.name}, {sheet.title}:{row_no}")
            records = []
            for row_no, values in rows:
                if all(v is None for v in values):
                    continue
                row = {"source_sheet": sheet.title, "source_row": row_no}
                conditions = {}
                for title, key, value in zip(titles, keys, values):
                    if not title or value is None:
                        continue
                    if key:
                        row[key] = str(value).strip()
                    else:
                        conditions[title] = value.isoformat() if hasattr(value, "isoformat") else value
                if not row.get("sample_id") or not row.get("data_file"):
                    raise ValueError(f"Incomplete sample/file mapping in {path.name}, {sheet.title}:{row_no}")
                if conditions:
                    row["conditions"] = conditions
                if "role" in row or "sample_type" in row:
                    row["role"] = sample_role(row.get("role", row.get("sample_type")))
                records.append(row)
            tables.append((records, notes))
    finally:
        book.close()
    if len(tables) > 1:
        raise ValueError(f"Multiple sample mapping tables in {path.name}; supply an explicit manifest.")
    return tables[0] if tables else None


def raw_method(path):
    header = path / "_HEADER.TXT"
    if not header.is_file():
        return None
    labels = {}
    for line in header.read_bytes().decode("utf-8", errors="replace").splitlines():
        key, _, value = line.partition(":")
        key = key.removeprefix("$$").strip()
        if key in ("Inlet Method", "MS Method") and value.strip():
            labels[key] = PureWindowsPath(value.strip()).name
    return " | ".join(labels[k] for k in ("Inlet Method", "MS Method") if k in labels) or None


def csv_source(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = set(reader.fieldnames or ())
        if not TRACE_COLUMNS <= fields:
            return None
        row = {"format": "trace_csv"}
        if "method_id" in fields:
            methods = {(r.get("method_id") or "").strip() for r in reader}
            if len(methods) > 1:
                raise ValueError(f"Multiple or incomplete method IDs in {path.name}")
            if methods and "" not in methods:
                row["method_id"] = methods.pop()
        return row


def dac_source(document):
    functions = document.get("functions")
    curves = document.get("curves")
    if not isinstance(functions, list) or not isinstance(curves, list):
        return None
    specs = []
    for fn in functions:
        kind = str(fn["type"]).casefold()
        if kind not in {"diode array", "scan", "sir"}:
            continue
        coordinates = set()
        for curve in curves:
            if curve.get("function") != fn["function"]:
                continue
            try:
                coordinate = float(curve["channel"])
            except (TypeError, ValueError, KeyError):
                continue  # TIC and other named vendor traces have no mass or wavelength.
            if math.isfinite(coordinate):
                coordinates.add(coordinate)
        if not coordinates:
            continue
        detector = "UV" if kind == "diode array" else "MS"
        spec = {"function": fn["function"], "detector": detector}
        spec["wavelengths_nm" if detector == "UV" else "masses"] = sorted(coordinates)
        if detector == "MS":
            spec["polarity"] = fn.get("polarity") if fn.get("polarity") in ("+", "-") else "unknown"
        if fn.get("intensity_unit"):
            spec["intensity_unit"] = fn["intensity_unit"]
        specs.append(spec)
    row = {"format": "dac", "functions": specs}
    if isinstance(document.get("method_id"), str) and document["method_id"].strip():
        row["method_id"] = document["method_id"].strip()
    return row


def injection_name(path):
    name = path.stem
    return name[:-4] if path.suffix.lower() == ".json" and name.lower().endswith(".raw") else name


def package_layout(source):
    raw_names = {"原始数据", "raw_data", "raw"}
    def raw_dirs(folder):
        return [p for p in folder.iterdir() if p.name.casefold() in raw_names
                and p.is_dir() and p.resolve().is_relative_to(source)]
    choices = raw_dirs(source)
    if not choices and not any(p.suffix for p in source.iterdir() if p.is_file() or p.suffix.lower() == ".raw"):
        wrappers = [p for p in source.iterdir() if not p.name.startswith(".") and not REPORT_NAME.search(p.name)
                    and p.is_dir() and p.resolve().is_relative_to(source)]
        if len(wrappers) == 1:
            choices = raw_dirs(wrappers[0])
    if len(choices) > 1:
        raise ValueError(f"Multiple raw input directories in {source}; supply an explicit manifest.")
    if choices:
        return choices[0], choices[0].parent
    return source, source


def load_batch(source_path):
    source = Path(source_path).resolve()
    if source.is_file() and source.suffix.lower() == ".json":
        manifest = read_json(source)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("samples"), list):
            raise ValueError(f"Expected a batch manifest with a samples list: {source}")
        return manifest, source.parent
    if not source.is_dir():
        raise ValueError(f"Expected an input directory or JSON batch manifest: {source}")
    allowed = source
    # Keep an explicit top-level manifest with its relative paths. Check all candidate peers below.
    direct_manifests = [p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".json"
                        and p.stem.casefold().replace("-", "_") in MANIFEST_NAMES]
    if direct_manifests:
        package = source
    else:
        source, package = package_layout(source)
    entries = sorted(source.iterdir(), key=lambda p: (p.name.casefold(), p.name))
    paths = [p for p in entries if not p.name.startswith((".", "~$"))
             and (p.suffix.lower() == ".raw" or
                  p.suffix.lower() in {".json", ".csv", ".xlsx"} and not REPORT_NAME.search(p.stem))]
    for path in paths:
        check_source(path, source)
    inputs = [p for p in paths if p.is_file() and not REPORT_NAME.search(p.stem)]
    json_files = [p for p in inputs if p.suffix.lower() == ".json"]
    manifests, numeric_json = [], {}
    for path in json_files:
        document = read_json(path)
        named = path.stem.casefold().replace("-", "_") in MANIFEST_NAMES
        samples = document.get("samples") if isinstance(document, dict) else None
        if named or isinstance(samples, list) and ("layout" in document or "task" in document
                or any(isinstance(s, dict) and ("data_file" in s or "path" in s) for s in samples)):
            if not isinstance(samples, list):
                raise ValueError(f"Expected a batch manifest with a samples list: {path}")
            manifests.append((path, document))
        elif isinstance(document, dict):
            numeric_json[path] = dac_source(document)
    if len(manifests) > 1:
        names = ", ".join(p.name for p, _ in manifests)
        raise ValueError(f"Multiple batch manifests; select one explicitly: {names}")
    if manifests:
        return checked_manifest(manifests[0][1], source, allowed)

    acquisitions = {}
    for path in paths:
        if path.suffix.lower() == ".raw" and (path.is_dir() or path.is_file()):
            check_raw_contents(path)
            row = {"format": "raw", "data_file": path.name}
            method = raw_method(path)
            if method:
                row["method_id"] = method
            key = injection_name(path).casefold()
            if key in acquisitions:
                raise ValueError(f"Ambiguous acquisition names for {key}; supply a batch manifest.")
            acquisitions[key] = row
    for path in inputs:
        suffix = path.suffix.lower()
        if suffix == ".csv":
            try:
                row = csv_source(path)
            except UnicodeDecodeError as error:
                raise ValueError(f"Expected UTF-8 CSV: {path.name}") from error
        elif suffix == ".json":
            row = numeric_json.get(path)
        else:
            continue
        if row is None:
            continue
        key = injection_name(path).casefold()
        previous = acquisitions.get(key, {})
        if previous and (previous["format"] != "raw" or "path" in previous):
            raise ValueError(f"Multiple numeric exports for {key}; select them in a manifest.")
        if previous.get("method_id") and row.get("method_id") not in (None, previous["method_id"]):
            raise ValueError(f"Conflicting method IDs for {path.name}; verify the acquisition mapping.")
        acquisitions[key] = {**previous, **row, "data_file": previous.get("data_file", path.name), "path": path.name}

    mappings = []
    mapping_paths = [p for p in inputs if p.suffix.lower() == ".xlsx"]
    if package != source:
        for dirname in ("输入", "inputs"):
            extra = package / dirname
            if extra.is_dir() and extra.resolve().is_relative_to(allowed):
                mapping_paths.extend(p for p in extra.glob("*.xlsx") if p.resolve().is_relative_to(allowed))
    for path in mapping_paths:
        if path.name.startswith("~$") or REPORT_NAME.search(path.stem) or not MAPPING_NAME.search(path.stem):
            continue
        mapping = worksheet_mapping(path)
        if mapping is None:
            mapping = grid_mapping(path, acquisitions)
            if mapping is not None and package != source:
                explicit_standards(package, acquisitions, mapping[0], allowed)
        if mapping is not None:
            mappings.append((path, *mapping))
    if len(mappings) > 1:
        raise ValueError("Multiple sample mapping workbooks; select the inputs with a batch manifest.")
    manifest = {"layout": "individual", "samples": []}
    if mappings:
        book, rows, notes = mappings[0]
        manifest.update(source_workbook=str(book) if book.parent != source else book.name, source_notes=notes)
        seen = set()
        derived = derived_equivalents(rows, notes)
        for row in rows:
            filename = row["data_file"]
            if Path(filename).name != filename or PureWindowsPath(filename).name != filename:
                raise ValueError(f"Mapping outside the input directory: {filename}; use an explicit manifest.")
            check_source(source / filename, allowed)
            key = injection_name(Path(filename)).casefold()
            if key in seen:
                raise ValueError(f"Duplicate mapped acquisition {filename} in {book.name}")
            seen.add(key)
            acquisition = acquisitions.pop(key, {})
            if acquisition and filename.casefold() not in {
                acquisition["data_file"].casefold(), acquisition.get("path", "").casefold()
            }:
                raise ValueError(f"Mapped file {filename} differs from discovered file for the same injection.")
            if row.get("method_id") and acquisition.get("method_id") not in (None, row["method_id"]):
                raise ValueError(f"Conflicting mapping and acquisition method IDs for {filename}")
            record = {**acquisition, **row, "injection_id": row.get("injection_id", injection_name(Path(filename)))}
            if acquisition:
                record["data_file"] = acquisition["data_file"]
            conditions = record.get("conditions", {})
            for field in sorted(derived):
                if record.get("role") == "reaction" and field in conditions:
                    record.setdefault("supplementary_conditions", {})[field] = conditions.pop(field)
            if conditions:
                record["conditions"] = {k: int(v) if isinstance(v, float) and v.is_integer() else v
                                        for k, v in sorted(conditions.items())}
            manifest["samples"].append(record)
        if any(row.get("well") or row.get("plate_id") for row in rows):
            manifest["layout"] = "plate"
    for row in acquisitions.values():
        name = injection_name(Path(row["data_file"]))
        record = {**row, "sample_id": name, "injection_id": name}
        if mappings:
            record.update(role="unknown", mapping_status="not_in_sample_table")
        manifest["samples"].append(record)
    if not manifest["samples"]:
        raise ValueError(f"No input manifest, RAW acquisitions, trace CSV or numeric DAC exports found in {source}")
    return manifest, source
