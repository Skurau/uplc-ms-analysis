"""Check the structure of a four-file UPLC-MS delivery without saving it."""

import argparse
from datetime import date, datetime, time
import json
from pathlib import Path
import re
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pypdf import PdfReader
from pypdf.errors import PdfReadError


FILE_NAMES = {
    "01": ("Template_Results", ".xlsx"),
    "02": ("Sample_Evidence", ".pdf"),
    "03": ("Plate_Summary", ".pdf"),
    "04": ("Client_Summary", ".xlsx"),
}
REQUIRED = (
    "Name", "Source_ID", "Role", "Primary_IS", "P_RT_min", "P_Area", "IS_RT_min",
    "IS_Area", "Response", "Relative_Yield", "Yield", "Response_Status",
    "Review_Status", "Quant_Validity", "Evidence_Page",
)
NUMBER_FORMATS = {
    "P_RT_min": "0.00",
    "P_Area": "0.00",
    "IS_RT_min": "0.00",
    "IS_Area": "0.00",
    "Response": "0.0000",
    "Relative_Yield": "0.0%",
    "Yield": "0.0%",
    "Injection_Volume_uL": "0.000",
    "Quant_Wavelength_nm": "0",
}


def find_deliverables(directory):
    files = {}
    project_releases = set()
    for number, (label, extension) in FILE_NAMES.items():
        candidates = list(directory.glob(f"*_{number}_{label}_*{extension}"))
        if len(candidates) != 1:
            raise ValueError(f"Expected one {number}_{label} file, found {len(candidates)}")
        file = candidates[0]
        match = re.fullmatch(rf"([A-Za-z0-9_.-]+)_{number}_{label}_([A-Za-z0-9_.-]+)", file.stem)
        if not match:
            raise ValueError(f"Filename must contain an ASCII project and release: {file.name}")
        files[number] = file
        project_releases.add(match.groups())
    if len(project_releases) != 1:
        raise ValueError("Project and release in the four filenames must match.")
    return files


def inspect_summary(path, evidence_pages, issues):
    book = load_workbook(path, data_only=False)
    try:
        if book.sheetnames != ["Results", "Dictionary"]:
            issues.append("04: expected Results, Dictionary in that order.")
            return 0
        for sheet in book:
            if sheet.freeze_panes != "A2":
                issues.append(f"04 {sheet.title}: expected only the first row frozen at A2.")
            off_center = [
                cell.coordinate
                for row in sheet.iter_rows()
                for cell in row
                if cell.value is not None
                and (cell.alignment.horizontal != "center" or cell.alignment.vertical != "center")
            ]
            if off_center:
                examples = ", ".join(off_center[:5])
                issues.append(
                    f"04 {sheet.title}: {len(off_center)} nonempty cells must be "
                    f"centered horizontally and vertically (e.g. {examples})."
                )
        results = book["Results"]
        if len(results.tables) != 1 or results.auto_filter.ref:
            issues.append("04 Results: expected one Excel table and no overlapping sheet AutoFilter.")
        columns = {}
        for cell in results[1]:
            key = cell.value
            if isinstance(key, str) and key:
                if key in columns:
                    issues.append(f"04 Results: duplicate header {key}.")
                columns[key] = cell.column
        if any(key.casefold() == "quan_trace" for key in columns):
            issues.append("04 Results: Quan_Trace must be absent.")
        for field in REQUIRED:
            if field not in columns:
                issues.append(f"04 Results: missing field {field}.")
            elif results.column_dimensions[results.cell(1, columns[field]).column_letter].hidden:
                issues.append(f"04 Results: required field {field} is hidden.")
        seen_sources = set()
        last_page = 0
        count = 0
        date_fields = {"Acq_Date": (date, datetime), "Acq_Time": (time,)}
        for row in results.iter_rows(min_row=2):
            if all(cell.value is None for cell in row):
                continue
            count += 1
            row_no = row[0].row
            if "Source_ID" in columns:
                id_value = row[columns["Source_ID"] - 1].value
                if not isinstance(id_value, str) or not id_value.strip() or id_value in seen_sources:
                    issues.append(f"04 row {row_no}: Source_ID must be nonempty and unique.")
                else:
                    seen_sources.add(id_value)
            if "Evidence_Page" in columns:
                page = row[columns["Evidence_Page"] - 1].value
                if type(page) is not int or not (last_page < page <= evidence_pages):
                    issues.append(f"04 row {row_no}: Evidence_Page must increase within the physical 02 pages.")
                else:
                    last_page = page
            for field, expected in NUMBER_FORMATS.items():
                if field not in columns:
                    continue
                cell = row[columns[field] - 1]
                if cell.value is not None and (
                    cell.data_type != "n" or cell.number_format != expected
                ):
                    issues.append(f"04 row {row_no}: {field} requires a numeric cell displayed as {expected}.")
            for field, types in date_fields.items():
                if field in columns:
                    cell = row[columns[field] - 1]
                    if cell.value is not None and not isinstance(cell.value, types):
                        issues.append(f"04 row {row_no}: {field} must use the Excel date/time type.")
        if not count:
            issues.append("04 Results: no sample records.")
        return count
    finally:
        book.close()


def inspect(directory):
    files = find_deliverables(directory)
    issues = []
    template = load_workbook(files["01"], data_only=False)
    try:
        for sheet in template:
            if getattr(sheet, "freeze_panes", None):
                view = sheet.sheet_view.pane
                if view is None or view.state in {"frozen", "frozenSplit"}:
                    issues.append(f"01 {sheet.title}: remove frozen rows and columns.")
    finally:
        template.close()

    page_counts = {}
    for number in ("02", "03"):
        with files[number].open("rb") as stream:
            report = PdfReader(stream)
            page_counts[number] = len(report.pages)
            if not page_counts[number]:
                issues.append(f"{number}: no PDF pages.")
            if not report.outline:
                issues.append(f"{number}: missing PDF bookmarks.")
    records = inspect_summary(files["04"], page_counts["02"], issues)
    return {
        "checked_files": [file.name for file in files.values()],
        "result_records": records,
        "pdf_pages": page_counts,
        "issues": issues,
        "manual_checks": [
            "Native Excel read-only open, object and historical formula preservation",
            "Horizontal and vertical alignment of cells written to 01 for this analysis",
            "PDF readability, plot layout, and actual navigation targets",
            "Source identity, cross-file scientific values, scope, and reproducibility",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        report = inspect(args.directory)
    except (OSError, ValueError, BadZipFile, InvalidFileException, PdfReadError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(bool(report["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
