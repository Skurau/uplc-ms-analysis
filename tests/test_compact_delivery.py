import json
from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.hyperlink import Hyperlink
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, TextStringObject

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from check_delivery import inspect
from compact_delivery import REQUIRED, check_conditions, inspect_compact
from delivery_language import label


class CompactDeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.pdf = self.directory / "Batch_Evidence_v1.pdf"
        self.book = self.directory / "Batch_Results_v1.xlsx"
        self.manifest = self.directory / "batch.json"
        self.manifest.write_text(json.dumps({"samples": [{"injection_id": "I1"}, {"injection_id": "I10"}]}))
        self.report()

    def report(self, bookmark="I10", text="I1", extra_page=False, language=None):
        writer = PdfWriter()
        if language:
            writer.root_object[NameObject("/Lang")] = TextStringObject(language)
        page = writer.add_blank_page(300, 200)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 25 60 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(content)
        writer.add_blank_page(300, 200)
        writer.add_outline_item(bookmark, 1)
        if extra_page:
            writer.add_blank_page(300, 200)
        writer.write(self.pdf)

    def workbook(self, second="I10", *, link=None, page=None, rt=None, conditions_first=True, groups=()):
        wb = Workbook()
        wb.active.title = "Template"
        if groups is not None:
            conditions = wb.create_sheet("Conditions", 0 if conditions_first else 1)
            conditions.append(["Substrate", "Peak_Group", "Group_RT_min", "Level 1", "Level 2"])
            for g in groups:
                conditions.append(g)
        results = wb.create_sheet("Results")
        results.append(["Batch one"])
        results.append(["Optional"] + list(REQUIRED))
        for i, source in enumerate(("I1", second), 3):
            target_page = i - 2 if page is None else page
            results.append([None, "Sample", source, rt, "review", target_page])
            target_cell = results[f"F{i}"]
            if link is None and i == 3:
                target_cell.hyperlink = Hyperlink(ref=target_cell.coordinate, target=self.pdf.name, location=f"page={target_page}")
            else:
                target_cell.hyperlink = link or self.pdf.name + f"#page={target_page}"
        wb.save(self.book)

    def findings(self, **kwargs):
        self.workbook(**kwargs)
        return "; ".join(inspect(self.directory, manifest=self.manifest)["issues"])

    def localized_book(self, language, section_language=None, status_language=None):
        section_language = section_language or language
        status_language = status_language or section_language
        self.workbook()
        book = load_workbook(self.book)
        sh = book["Results"]
        sh.title = label("Results", language)
        for cell in sh[2][1:]:
            cell.value = label(cell.value, language)
        sh.cell(2, 7, label("Response", language))
        sh.cell(3, 7, 0.0)
        conditions = book["Conditions"]
        conditions.title = label("Conditions", language)
        header = [label(k, language) for k in ("Substrate", "Peak_Group", "Group_RT_min")] + ["DIPEA", "原液"]
        for n, value in enumerate(header, 1):
            conditions.cell(1, n, value)
        conditions.append(["SM-1", "P1", 1.13, 0.4, 0])
        conditions.append([label("Single-condition detections", section_language)])
        conditions.append(header)
        conditions.append(["SM-1", "P1", 1.13, label("Detected", status_language),
                           label("Verified not detected", status_language)])
        book.save(self.book)
        book.close()

    def test_localized_reports_preserve_source_and_condition_labels(self):
        for language, pdf_tag in (("zh", "zh-CN"), ("en", "en")):
            with self.subTest(language=language):
                self.report(language=pdf_tag)
                self.localized_book(language)
                for requested in (None, language):
                    result = inspect_compact(self.directory, self.manifest, compare_conditions=True, language=requested)
                    self.assertEqual(result["issues"], [])
                    self.assertEqual((result["comparison_groups"], result["single_condition_groups"]), (1, 1))

    def test_requested_language_rejects_opposite_optional_field_or_status(self):
        self.report(language="zh-CN")
        self.localized_book("zh", status_language="en")
        book = load_workbook(self.book)
        book[label("Results", "zh")].cell(2, 7, "Response")
        book.save(self.book)
        book.close()
        issues = "; ".join(inspect_compact(self.directory, language="zh")["issues"])
        self.assertIn("Response", issues)
        self.assertIn("detection statuses", issues)

    def test_legacy_mixed_workbook_requires_automatic_mode(self):
        self.localized_book("en", section_language="zh")
        self.assertEqual(inspect_compact(self.directory)["issues"], [])
        self.report(language="en")
        self.assertIn("section title", "; ".join(inspect_compact(self.directory, language="en")["issues"]))

    def test_explicit_language_checks_evidence_declaration(self):
        self.localized_book("en")
        for declaration in (None, "zh-CN"):
            with self.subTest(declaration=declaration):
                self.report(language=declaration)
                self.assertTrue(inspect_compact(self.directory, language="en")["issues"])

    def test_dedicated_pages_text_and_bookmark(self):
        self.assertEqual(self.findings(), "")
        result = inspect(self.directory)
        self.assertEqual((result["profile"], result["result_records"]), ("compact", 2))

    def test_vertical_pane_divider(self):
        self.workbook()
        book = load_workbook(self.book)
        book["Conditions"].freeze_panes = "A6"
        sheet = book.create_sheet("Details")
        sheet.freeze_panes = "C6"
        for state in ("frozen", "split"):
            with self.subTest(state=state):
                sheet.sheet_view.pane.state = state
                book.save(self.book)
                self.assertEqual(inspect_compact(self.directory)["issues"],
                                 ["Details: remove the vertical pane divider; freeze rows only."])
        book.close()

    def test_reject_shared_pages_extra_pages_and_wrong_manifest_order(self):
        self.assertIn("shared by 2 records", self.findings(page=1))
        self.report(extra_page=True)
        self.assertIn("3 pages for 2 records", self.findings())
        self.report()
        self.manifest.write_text(json.dumps({"samples": [{"injection_id": "I10"}, {"injection_id": "I1"}]}))
        self.assertIn("expected evidence page 1 in manifest order", self.findings())

    def test_no_partial_or_wrong_page_locator(self):
        self.report(bookmark="I10", text="Sample")
        self.assertIn("source I1 not identifiable", self.findings())
        self.assertIn("not identifiable", self.findings(page=2))
        self.assertIn("outside physical PDF", self.findings(page=3))

    def test_links_must_refer_to_matching_relative_file_and_page(self):
        for link in ("Other.pdf#page=1", "Batch_Evidence_v1.pdf#page=2", "Batch_Evidence_v1.pdf",
                     str(self.pdf) + "#page=1", "https://host/Batch_Evidence_v1.pdf#page=1"):
            with self.subTest(link=link):
                self.assertIn("matching relative PDF hyperlink", self.findings(link=link))

    def test_sources_and_rts(self):
        self.assertIn("duplicate Source_ID", self.findings(second="I1"))
        issues = self.findings(second="I3", rt="1.23 min")
        for expected in ("Missing result sources: I10", "Unexpected result sources: I3", "numeric time"):
            self.assertIn(expected, issues)
        self.assertIn("Place the Conditions sheet first", self.findings(conditions_first=False))

    def test_conditions_require_two_real_responses_per_distinct_group(self):
        g = ("A", "P1", 1.54, 0, 0.4)
        self.assertEqual(self.findings(groups=[g]), "")
        self.assertIn("duplicate substrate/peak group", self.findings(groups=[g, g]))
        self.assertIn("at least two conditions", self.findings(groups=[("A", "P1", 1.54, None, 0.4)]))

    def test_single_condition_counts_absent_empty_and_populated(self):
        numeric = ("A", "P1", 1.54, 0, 0.4)
        marker = ("单条件检出",)
        header = ("Substrate", "Peak_Group", "Level 1", "Level 2")
        header_rt = ("Substrate", "Peak_Group", "Group_RT_min", "Level 1", "Level 2")
        cases = (
            ([], None),
            ([marker, header], 0),
            ([marker, header, ("A", "P1", "已核实未检出", "检出"),
              ("B", "P1", "检出", "无法判定")], 2),
            ([marker, header_rt, ("A", "P1", 1.54, "无法判定", "检出")], 1),
        )
        for section, expected in cases:
            with self.subTest(section=section):
                self.workbook(groups=[numeric, *section])
                result = inspect(self.directory, manifest=self.manifest)
                self.assertEqual(result["issues"], [])
                self.assertEqual(result["comparison_groups"], 1)
                self.assertEqual(result["single_condition_groups"], expected)

    def test_single_condition_rejects_invalid_statuses_and_duplicate_groups(self):
        header = ("Substrate", "Peak_Group", "Level 1", "Level 2")
        start = [("单条件检出",), header]
        for statuses in (("检出", None), (0, "检出"), ("检出", "未检出"),
                         ("检出", "检出"), ("已核实未检出", "无法判定")):
            with self.subTest(statuses=statuses):
                self.assertIn("Conditions", self.findings(groups=[*start, ("A", "P1", *statuses)]))
        hit = ("A", "P1", "检出", "无法判定")
        self.assertIn("duplicate substrate/peak group", self.findings(groups=[*start, hit, hit]))

    def test_explicit_condition_comparison_requires_both_sections(self):
        section = [("单条件检出",), ("Substrate", "Peak_Group", "Level 1", "Level 2")]
        for groups, valid in ((None, False), ([], False), (section, True),
                              ([*section, ("A", "P1", "检出", "无法判定")], True)):
            with self.subTest(groups=groups):
                self.workbook(groups=groups)
                self.assertEqual(inspect(self.directory)["issues"], [])
                result = inspect(self.directory, manifest=self.manifest, compare_conditions=True)
                self.assertEqual(result["issues"] == [], valid, result["issues"])

    def test_only_one_planned_condition_cannot_support_a_single_condition_hit(self):
        sheet = Workbook().active
        header = ("Substrate", "Peak_Group", "Level 1")
        sheet.append(header)
        sheet.append(("单条件检出",))
        sheet.append(header)
        issues = []
        self.assertEqual(check_conditions(sheet, issues), (0, 0))
        self.assertEqual(issues, [])
        sheet.append(("A", "P1", "检出"))
        check_conditions(sheet, issues)
        self.assertIn("at least two conditions", issues[0])

    def test_single_condition_requires_own_marker_and_matching_header(self):
        marker = ("单条件检出",)
        header = ("Substrate", "Peak_Group", "Level 1", "Level 2")
        for section in (
            [marker], [marker, (), header], [("单条件检出", "extra"), header],
            [marker, ("Substrate", "Level 1", "Level 2")],
            [marker, ("Substrate", "Peak_Group", "Level 1")],
            [marker, (*header, "Level 3")], [marker, (*header, "Level 2")],
            [marker, ("Substrate", "Peak_Group", "Level 2", "Level 1")],
            [marker, ("extra", *header)], [marker, header, marker, header],
        ):
            with self.subTest(section=section):
                self.assertIn("Conditions", self.findings(groups=section))

    def test_profiles_and_mismatched_release(self):
        self.workbook()
        legacy = self.directory / "Batch_01_Template_Results_v1.xlsx"
        legacy.touch()
        with self.assertRaisesRegex(ValueError, "Both compact and full"):
            inspect(self.directory)
        self.assertEqual(inspect(self.directory, "compact")["issues"], [])
        with self.assertRaisesRegex(ValueError, "02_Sample_Evidence"):
            inspect(self.directory, "full")
        self.pdf.rename(self.directory / "Batch_Evidence_v2.pdf")
        with self.assertRaisesRegex(ValueError, "same ASCII project and release"):
            inspect(self.directory, "compact")


if __name__ == "__main__":
    unittest.main()
