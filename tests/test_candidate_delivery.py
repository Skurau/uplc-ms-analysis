import json
from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from candidate_delivery import (BOOK_NAME, SUMMARY_NAME, candidate_summary, candidate_tables, substrate_summary, validate_delivery,
                                write_candidate_delivery, write_candidate_sheets)
from check_delivery import inspect
import test_candidate_comparison as science_tests


def scientific_fixture():
    fixture = science_tests.CandidateComparisonTests()
    fixture.setUp()
    fixture.batch["samples"][0]["sample_id"] = "=sensitive-as-text"
    return {**fixture.peaks, "candidate_comparison": fixture.result()}


class CandidateDeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.data = scientific_fixture()

    def test_report_in_both_languages_and_independent_validation(self):
        for language, sheet, missing in (("en", "Conditions", "No minimum fold"), ("zh", "条件比较", "未预登记最小响应倍数")):
            with self.subTest(language=language):
                directory = self.directory / language
                directory.mkdir()
                write_candidate_delivery(directory, self.data, language=language)
                self.assertEqual(validate_delivery(directory, self.data), [])
                workbook = load_workbook(directory / BOOK_NAME)
                self.assertIsNone(workbook[sheet]["I2"].value)
                self.assertEqual(workbook.worksheets[1]["A2"].data_type, "s")
                workbook.close()
                self.assertIn(missing, (directory / SUMMARY_NAME).read_text("utf-8"))
                source = directory / "scientific.json"
                source.write_text(json.dumps(self.data), encoding="utf-8")
                self.assertEqual(inspect(directory, scientific=source)["issues"], [])

    def test_forged_rank_area_summary_and_additional_report_are_detected(self):
        write_candidate_delivery(self.directory, self.data)
        path = self.directory / BOOK_NAME
        for sheet, cell, value in (("Conditions", "H2", "a"), ("Candidate peaks", "K2", True),
                                    ("Condition pairs", "I2", 1.5), ("Results", "D2", "No qualifying pair")):
            workbook = load_workbook(path)
            workbook[sheet][cell] = value
            workbook.save(path)
            workbook.close()
            self.assertTrue(any(f"{sheet}!{cell}" in issue for issue in validate_delivery(self.directory, self.data)))
        (self.directory / SUMMARY_NAME).write_text("The other condition wins.", encoding="utf-8")
        (self.directory / "alternative.md").write_text("# Preferred conditions comparison", encoding="utf-8")
        issues = validate_delivery(self.directory, self.data)
        self.assertTrue(any(SUMMARY_NAME in i for i in issues))
        self.assertTrue(any("alternative.md" in i for i in issues))

    def test_compact_reuses_tables_and_checks_physical_pages(self):
        source = self.directory / "scientific.json"
        source.write_text(json.dumps(self.data), encoding="utf-8")
        pdf = self.directory / "P_Evidence_v1.pdf"
        writer = PdfWriter()
        for i, key in enumerate(("a", "b")):
            writer.add_blank_page(100, 100)
            writer.add_outline_item(key, i)
        writer.write(pdf)
        book = Workbook()
        del book[book.active.title]
        write_candidate_sheets(book, self.data, evidence_pdf=pdf.name)
        path = self.directory / "P_Results_v1.xlsx"
        book.save(path)
        report = inspect(self.directory, scientific=source, compare_conditions=True)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["comparison_groups"], 1)
        book["Results"].cell(2, book["Results"].max_column).hyperlink = pdf.name + "#page=2"
        book.save(path)
        book.close()
        self.assertTrue(any("link" in i for i in inspect(self.directory, scientific=source)["issues"]))

    def test_existing_files_are_preserved(self):
        path = self.directory / SUMMARY_NAME
        path.write_text("original", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            write_candidate_delivery(self.directory, self.data)
        self.assertEqual(path.read_text("utf-8"), "original")
        self.assertFalse((self.directory / BOOK_NAME).exists())

    def test_ordinary_attachments_do_not_act_as_results(self):
        write_candidate_delivery(self.directory, self.data)
        (self.directory / "README.md").write_text("# Instrument settings", encoding="utf-8")
        (self.directory / "sample_evidence.pdf").touch()
        self.assertEqual(validate_delivery(self.directory, self.data), [])
        extra = Workbook()
        extra.active.title = "Conditions"
        extra.save(self.directory / "analysis.xlsx")
        extra.close()
        self.assertTrue(any("analysis.xlsx" in i for i in validate_delivery(self.directory, self.data)))

    def test_substrate_scope_counts_identifiers_once_and_labels_unknown_substrates(self):
        def row(substrate, reaction, groups, status="paired_candidate"):
            return {"conditions": {"substrate_id": substrate}, "reaction_id": reaction,
                    "paired_group_ids": groups, "status": status}
        samples = [row("S01", "r1", ["g", "h"]), row("S01", "r2", ["j"]),
                   row("S02", "r1", [], "insufficient_target_sampling"), row(None, "r3", ["k"]),
                   row(None, "r3", []), row(None, None, []), row("S03", "unused", [], "not_reaction")]
        text = "\n".join(substrate_summary(samples, "en"))
        self.assertIn("1 of 2 registered substrates have dual-polarity candidates. S01.", text)
        self.assertIn("1 of 1 reaction groups without a substrate identifier", text)
        self.assertNotIn("S03", text)
        self.assertIn("1 reaction injections lack a registered substrate", text)
        text = "\n".join(substrate_summary(samples, "zh"))
        self.assertIn("2 个登记底物中，1 个有双极性候选。S01。", text)
        self.assertIn("未登记底物标识的反应组", text)

    def test_v3_reports_gated_order_and_separates_recurring_single_polarity(self):
        self.assertEqual(self.data["candidate_comparison"]["protocol"], "dual-polarity-candidates-v3")
        table = candidate_tables(self.data)["Conditions"]
        self.assertIn("registered margin", table[0][7])
        self.assertIsNone(table[1][7])
        self.assertNotIn("Preferred", str(table[0]))
        self.assertIn("independent reaction replicates", candidate_summary(self.data))
        fixture = science_tests.CandidateComparisonTests()
        fixture.setUp()
        fixture.peaks["observations"] = [o for o in fixture.peaks["observations"] if o["polarity"] == "+"]
        scientific = {**fixture.peaks, "candidate_comparison": fixture.result()}
        write_candidate_delivery(self.directory, scientific, language="zh")
        self.assertEqual(validate_delivery(self.directory, scientific), [])
        sheets = candidate_tables(scientific)
        self.assertEqual(len(sheets["Target sampling"]), 5)
        self.assertEqual(len(sheets["Single-polarity leads"]), 3)
        self.assertEqual(sheets["Single-polarity comparisons"][1][12], 2)
        self.assertEqual(len(sheets["Conditions"]), 1)
        summary = (self.directory / SUMMARY_NAME).read_text("utf-8")
        self.assertIn("1 组有同极性跨针匹配", summary)
        self.assertNotIn("首选", summary)

    def test_v3_validates_leader_and_replays_legacy_v2(self):
        candidate = self.data["candidate_comparison"]
        group, = candidate["groups"]
        group["observed_leader_injection_id"] = "b"
        with self.assertRaisesRegex(ValueError, "leader"):
            candidate_tables(self.data)
        group["comparisons"][0]["limitations"] = []
        group["blank_check"] = {"bl": {sign: {"status": "covered"} for sign in ("+", "-")}}
        group["leader_status"] = "registered_margin_met"
        candidate["parameters"]["min_leader_fold"] = 2
        with self.assertRaisesRegex(ValueError, "measured responses"):
            candidate_tables(self.data)
        fixture = science_tests.CandidateComparisonTests()
        fixture.setUp()
        fixture.add_covered_blank()
        fixture.review_measurements()
        fixture.batch["candidate_comparison"] = {"min_leader_fold": 2}
        verified = {**fixture.peaks, "candidate_comparison": fixture.result()}
        self.assertEqual(candidate_tables(verified)["Conditions"][1][7:9], ["b", "additive=B"])
        self.assertIn("| b | additive=B |", candidate_summary(verified))
        candidate["protocol"] = "dual-polarity-candidates-v2"
        del group["leader_status"]
        del candidate["parameters"]["min_leader_fold"]
        self.assertEqual(len(candidate_tables(self.data)["Conditions"][1]), 13)
        self.assertIn("| b | additive=B |", candidate_summary(self.data))
