"""Verify a compact results workbook and its linked evidence pages."""

from collections import Counter, defaultdict
from math import isfinite
from pathlib import PurePosixPath
import re

from delivery_language import COLUMN_LABELS, check_pdf_language, label
from review_discovery import read_json, rows


REQUIRED = ("Name", "Source_ID", "Candidate_RT_min", "Decision", "Evidence_Page")
SINGLE_TITLE = "Single-condition detections"
DETECTION_STATES = ("Detected", "Verified not detected", "Indeterminate")


def compact_files(directory):
    books = [p for p in directory.glob("*_Results_*.xlsx")
             if p.is_file() and not p.name.startswith("~$") and "_01_Template_Results_" not in p.name]
    pdfs = [p for p in directory.glob("*_Evidence_*.pdf")
            if p.is_file() and "_02_Sample_Evidence_" not in p.name]
    return books, pdfs


def manifest_issues(path, sources, evidence_pages=None):
    if path is None:
        return []
    samples = rows(read_json(path), "samples")
    ids = [record.get("injection_id") for record in samples]
    if any(not isinstance(x, str) or not x.strip() for x in ids):
        raise ValueError("Manifest samples require nonempty injection_id values.")
    counts = Counter(ids)
    findings = []
    for label, values in (("Duplicate manifest injections", [v for v, n in counts.items() if n > 1]),
                          ("Missing result sources", counts.keys() - sources),
                          ("Unexpected result sources", sources - counts.keys())):
        if values:
            findings.append(f"{label}: {', '.join(sorted(values))}")
    if evidence_pages is not None:
        for expected_page, source in enumerate(ids, 1):
            if source in evidence_pages and evidence_pages[source] != expected_page:
                findings.append(f"{source}: expected evidence page {expected_page} in manifest order.")
    return findings


def matches_link(cell, pdf_name, page):
    link = cell.hyperlink
    if not link or not link.target:
        return False
    path, marker, fragment = link.target.replace("\\", "/").partition("#")
    if marker and link.location:
        return False
    return (PurePosixPath(path) == PurePosixPath(pdf_name)
            and (fragment if marker else link.location) == f"page={page}")


def has_label(text, value):
    return bool(value and re.search(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])", text))


def page_labels(reader):
    labels = defaultdict(list)

    def visit(items):
        for dest in items:
            if isinstance(dest, list):
                visit(dest)
            else:
                index = reader.get_destination_page_number(dest)
                if index is not None and index >= 0:
                    labels[index + 1].append(dest.title)

    visit(reader.outline)
    return labels


def data_table(sheet, required):
    data = iter(sheet.rows)
    for row in data:
        keys = [cell.value for cell in row]
        if all(key in keys for key in required):
            labels = [key for key in keys if key is not None]
            if len(labels) != len(set(labels)):
                raise ValueError(f"{sheet.title} has duplicate headers.")
            return {key: n for n, key in enumerate(keys) if key is not None}, data
    raise ValueError(f"{sheet.title} needs a header row containing {', '.join(required)}.")


def check_column_language(headers, language, issues, where):
    opposite = "zh" if language == "en" else "en"
    wrong = [label(key, opposite) for key in COLUMN_LABELS if label(key, language) != label(key, opposite)
             and label(key, opposite) in headers]
    if wrong:
        issues.append(f"{where}: columns outside requested language {language}: {', '.join(wrong)}.")


def check_conditions(sheet, issues, language=None):
    locale = language or ("zh" if sheet.title == label("Conditions", "zh") else "en")
    substrate_col, group_col, rt_col = (label(key, locale) for key in ("Substrate", "Peak_Group", "Group_RT_min"))
    cols, rows_ = data_table(sheet, (substrate_col, group_col))
    descriptor_keys = {key for key, n in cols.items() if n < cols[group_col]}
    if language:
        check_column_language(descriptor_keys, language, issues, sheet.title)
        other_rt = label("Group_RT_min", "zh" if language == "en" else "en")
        if other_rt != rt_col and other_rt in cols:
            issues.append(f"{sheet.title}: {other_rt} outside requested language {language}.")

    def condition_columns(headers):
        return {key: n for key, n in headers.items()
                if n > headers[group_col] and key not in (rt_col, substrate_col)}

    levels = condition_columns(cols)
    numeric_groups = set()
    single_groups = None
    markers = {label(SINGLE_TITLE, lang): lang for lang in ("en", "zh")}
    states = ()
    for row in rows_:
        populated = [cell.value for cell in row if cell.value is not None]
        if not populated:
            continue
        where = f"Conditions row {row[0].row}"
        if len(populated) == 1 and populated[0] in markers:
            status_language = markers[populated[0]]
            if status_language != locale and (language or locale != "en"):
                issues.append(f"{where}: section title outside expected language {locale}.")
            states = tuple(label(key, status_language) for key in DETECTION_STATES)
            if single_groups is not None:
                issues.append(f"{where}: duplicate single-condition section.")
                break
            single_groups = set()
            header = next(rows_, ())
            cols = {cell.value: n for n, cell in enumerate(header) if cell.value is not None}
            if (substrate_col not in cols or group_col not in cols
                    or len(cols) != sum(cell.value is not None for cell in header)):
                issues.append(f"{where}: single-condition section requires an immediate header with unique columns.")
                break
            single_levels = condition_columns(cols)
            descriptors = {key for key, n in cols.items() if n < cols[group_col]}
            if (not single_levels or list(single_levels) != list(levels)
                    or not descriptors <= descriptor_keys | {rt_col}):
                issues.append(f"{where}: single-condition columns must match the numeric-table conditions in order.")
                break
            levels = single_levels
            continue
        group = row[cols[group_col]].value
        substrate = row[cols[substrate_col]].value
        groups = numeric_groups if single_groups is None else single_groups
        if group in (None, "") or substrate in (None, "") or (substrate, group) in groups:
            issues.append(f"{where}: missing or duplicate substrate/peak group.")
        groups.add((substrate, group))
        values = [row[n].value for n in levels.values()]
        if single_groups is None:
            numbers = [v for v in values if v is not None]
            if len(numbers) < 2 or not all(type(v) in (int, float) and isfinite(v) for v in numbers):
                issues.append(f"{where}: a comparable group needs numeric results for at least two conditions.")
        else:
            if any(cell.value is not None and n not in cols.values() for n, cell in enumerate(row)):
                issues.append(f"{where}: single-condition record contains a value without a column header.")
            if len(values) < 2 or values.count(states[0]) != 1 or any(v not in states for v in values):
                issues.append(f"{where}: at least two conditions need detection statuses, including exactly one {states[0]}.")
    return len(numeric_groups), len(single_groups) if single_groups is not None else None


def inspect_compact(directory, manifest=None, *, compare_conditions=False, language=None, scientific=None):
    from openpyxl import load_workbook
    from pypdf import PdfReader

    books, pdfs = compact_files(directory)
    if len(books) != 1 or len(pdfs) != 1:
        raise ValueError(f"Expected one compact Results workbook and one Evidence PDF; found {len(books)} and {len(pdfs)}.")
    book_path, pdf_path = books[0], pdfs[0]
    match = re.fullmatch(r"([A-Za-z0-9_.-]+)_Results_([A-Za-z0-9_.-]+)", book_path.stem)
    if not match or pdf_path.name != f"{match[1]}_Evidence_{match[2]}.pdf":
        raise ValueError("Compact filenames must identify the same ASCII project and release.")

    issues = []
    sources = set()
    locators = []
    group_count = single_count = None
    book = load_workbook(book_path)
    try:
        for sheet in book.worksheets:
            if any(view.pane and view.pane.xSplit for view in sheet.views.sheetView):
                issues.append(f"{sheet.title}: remove the vertical pane divider; freeze rows only.")
        workbook_language = language or ("en" if "Results" in book.sheetnames else "zh")
        conditions = label("Conditions", workbook_language)
        results = label("Results", workbook_language)
        if scientific is not None:
            from candidate_delivery import candidate_workbook_issues, other_report_issues
            issues.extend(candidate_workbook_issues(book, scientific, language=workbook_language,
                                                   evidence_pdf=pdf_path.name))
            groups = scientific["candidate_comparison"]["groups"]
            group_count = sum(bool(g["comparisons"]) for g in groups)
            single_count = sum(g["status"] == "single_injection" for g in groups)
            issues.extend(other_report_issues(directory, {book_path, pdf_path}))
        elif conditions in book.sheetnames:
            if book.sheetnames[0] != conditions:
                issues.append(f"Place the {conditions} sheet first when present.")
            group_count, single_count = check_conditions(book[conditions], issues, language)
        elif language and label("Conditions", "zh" if language == "en" else "en") in book.sheetnames:
            issues.append(f"Conditions sheet outside requested language {language}; expected {conditions}.")
        if compare_conditions and single_count is None:
            issues.append("Condition comparisons require a Conditions sheet with a single-condition detection section.")
        if results not in book.sheetnames:
            raise ValueError(f"Compact workbook requires a {results} sheet.")
        sheet = book[results]
        cols, data = data_table(sheet, [label(k, workbook_language) for k in REQUIRED])
        if language:
            check_column_language(cols, language, issues, results)
        required_cols = {k: cols[label(k, workbook_language)] for k in REQUIRED}
        for row in data:
            key_cells = {k: row[n] for k, n in required_cols.items()}
            if all(row[n].value is None for n in cols.values()):
                continue
            where = f"Results row {row[0].row}"
            name, source, rt, decision, page = (key_cells[k].value for k in REQUIRED)
            for k, val in (("Name", name), ("Source_ID", source), ("Decision", decision)):
                if not isinstance(val, str) or not val.strip() or key_cells[k].data_type == "f":
                    issues.append(f"{where}: {k} requires a nonempty text value.")
            if isinstance(source, str):
                if source in sources:
                    issues.append(f"{where}: duplicate Source_ID {source}.")
                sources.add(source)
            if rt is not None and (type(rt) not in (int, float) or not isfinite(rt) or rt < 0):
                issues.append(f"{where}: Candidate_RT_min must be a nonnegative numeric time or blank.")
            for field in ("Response", "Yield", "Relative_Yield"):
                local = label(field, workbook_language)
                if local in cols:
                    value = row[cols[local]].value
                    if value is not None and (type(value) not in (int, float) or not isfinite(value)):
                        issues.append(f"{where}: {field} requires a finite numeric result or a blank.")
            if type(page) is not int or page < 1 or not matches_link(key_cells["Evidence_Page"], pdf_path.name, page):
                issues.append(f"{where}: Evidence_Page needs a physical page and a matching relative PDF hyperlink with #page=N.")
            locators.append((where, name, source, page))
    finally:
        book.close()
    if not locators:
        issues.append("Results contains no injection records.")
    issues.extend(manifest_issues(manifest, sources, {source: page for _, _, source, page in locators}))

    with pdf_path.open("rb") as stream:
        pdf = PdfReader(stream)
        if language:
            check_pdf_language(pdf, language, issues, pdf_path.name)
        count = len(pdf.pages)
        if not count:
            issues.append("Evidence PDF has no pages.")
        if count != len(locators):
            issues.append(f"Expected one physical page per record: found {count} pages for {len(locators)} records.")
        used = Counter(page for _, _, _, page in locators if type(page) is int)
        for page, records in used.items():
            if records > 1:
                issues.append(f"Evidence page {page} is shared by {records} records; each needs its own page.")
        labels = page_labels(pdf)
        text_cache = {}
        names = Counter(name for _, name, _, _ in locators)
        for where, name, source, page in locators:
            if type(page) is not int or not 1 <= page <= count:
                issues.append(f"{where}: Evidence_Page outside physical PDF pages.")
                continue
            unique_name = name if names[name] == 1 and (name == source or name not in sources) else None
            identifiers = [x for x in (source, unique_name) if isinstance(x, str) and x.strip()]
            if any(has_label(title, x) for title in labels[page] for x in identifiers):
                continue
            if page not in text_cache:
                text_cache[page] = pdf.pages[page - 1].extract_text() or ""
            if not any(has_label(text_cache[page], x) for x in identifiers):
                issues.append(f"{where}: source {source} not identifiable on evidence page {page} or its bookmarks.")
    return {"profile": "compact", "checked_files": [book_path.name, pdf_path.name],
            "result_records": len(locators), "comparison_groups": group_count, "single_condition_groups": single_count,
            "pdf_pages": {"evidence": count}, "issues": issues,
            "manual_checks": (["PDF peak traces and annotations; only page identity and links were verified",
                               "Peak identity and correspondence with raw acquisitions"] if scientific is not None else
                              ["Plot legibility and interpretations", "Consistency of reported results with source data"])}
