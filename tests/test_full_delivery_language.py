from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.worksheet.table import Table
from pypdf import PdfWriter
from pypdf.generic import NameObject, TextStringObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_delivery import FILE_NAMES, REQUIRED, inspect
from delivery_language import label


class FullLanguageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.files = {
            n: self.directory / f"Batch_{n}_{token}_v1{suffix}"
            for n, (token, suffix) in FILE_NAMES.items()
        }
        template = Workbook()
        template.active.title = "Source PL-1"
        template.save(self.files["01"])

    def pdf(self, number, tag):
        writer = PdfWriter()
        writer.add_blank_page(width=220, height=160)
        writer.add_outline_item("S001", 0)
        if tag:
            writer.root_object[NameObject("/Lang")] = TextStringObject(tag)
        writer.write(self.files[number])

    def summary(self, language, overrides=None, invalid_response=False):
        overrides = overrides or {}
        book = Workbook()
        result = book.active
        result.title = label("Results", language)
        dictionary = book.create_sheet(label("Dictionary", language))
        dictionary.append(["Field"])
        fields = (*REQUIRED, "Product_Formula", "Acq_Date")
        result.append([overrides.get(field, label(field, language)) for field in fields])
        record = {"Name": "Sample 01", "Source_ID": "I1", "Evidence_Page": 1}
        if invalid_response:
            record["Response"] = "0.02"
        result.append([record.get(field) for field in fields])
        for sheet in book:
            sheet.freeze_panes = "A2"
            for row in sheet:
                for cell in row:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
        result.add_table(Table(displayName="ResultsTable", ref=result.dimensions))
        book.save(self.files["04"])

    def test_explicit_languages_and_legacy_automatic_sheet_detection(self):
        for lang, tag in (("zh", "zh-CN"), ("en", "en-GB")):
            with self.subTest(language=lang):
                self.summary(lang)
                self.pdf("02", tag)
                self.pdf("03", tag)
                self.assertEqual(inspect(self.directory, profile="full", language=lang)["issues"], [])
                self.pdf("02", None)
                self.pdf("03", None)
                self.assertEqual(inspect(self.directory)["issues"], [])

    def test_explicit_language_checks_both_pdf_catalogs(self):
        self.summary("zh")
        self.pdf("02", "en")
        self.pdf("03", None)
        issues = inspect(self.directory, language="zh")["issues"]
        for number in ("02", "03"):
            self.assertTrue(any(self.files[number].name in issue and "/Lang" in issue for issue in issues))
        self.assertEqual(len(issues), 2)

    def test_wrong_headers_and_localized_numeric_validation(self):
        self.pdf("02", "zh")
        self.pdf("03", "zh")
        self.summary("zh", {"Source_ID":"Source_ID", "Product_Formula":"Product_Formula"}, invalid_response=True)
        issues = inspect(self.directory, language="zh")["issues"]
        for field in ("Source_ID", "Product_Formula"):
            self.assertTrue(any(label(field, "zh") in issue for issue in issues))
        self.assertTrue(any("numeric cell" in issue for issue in issues))
        self.summary("en")
        self.assertTrue(any("字段说明" in issue for issue in inspect(self.directory, language="zh")["issues"]))
