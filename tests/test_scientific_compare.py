from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from compare_runs import cross_machine_diff, record_digest, scientific_diff
from candidate_delivery import BOOK_NAME, SUMMARY_NAME, write_candidate_delivery


class ScientificCompareTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a = Path(temp.name) / "scientific.json"
        self.b = Path(temp.name) / "b.json"
        self.data = {"schema": "uplc-first-analysis-v1", "task": ["known_target"], "status": "complete",
                     "inputs": [{"injection_id": "s", "source_sha256": "a" * 64}], "samples": [{"injection_id": "s"}],
                     "observations": {"peaks": [{"area": 1.0}]}, "tracking": {},
                     "target_screen": {}, "selection": [], "limitations": []}
        self.a.write_text(json.dumps(self.data), encoding="utf-8")

    def test_cli_directory_and_key_order(self):
        self.b.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8-sig")
        cli = subprocess.run([sys.executable, "-B", str(SCRIPTS / "compare_runs.py"), "--scientific",
                              str(self.a.parent), str(self.b)], capture_output=True, check=True)
        result = json.loads(cli.stdout)
        self.assertEqual(result["scope"], "scientific_records")
        self.assertTrue(result["scientific_values_equal"])
        self.assertEqual(result["reference_sha256"], result["comparison_sha256"])
        self.assertEqual(len(result["reference_sha256"]), 64)

    def test_exact_numerical_type_and_array_differences(self):
        for values, field in [([{"area": math.nextafter(1., 2.)}], "[0].area"),
                              ([{"area": 1}], "[0].area"), ([{"area": 1.0}, {}], "[1]"),
                              ([{"area": 1.0, "quality": "checked"}], "[0].quality")]:
            with self.subTest(values=values):
                self.data["observations"]["peaks"] = values
                self.b.write_text(json.dumps(self.data), encoding="utf-8")
                result = scientific_diff(self.a, self.b)
                self.assertEqual(result["exit_code"], 1)
                self.assertEqual(result["first_difference"], "$.observations.peaks" + field)
                self.assertNotEqual(result["reference_sha256"], result["comparison_sha256"])

    def test_record_only_mode_reports_unbound_environment(self):
        runs = [self.a.parent / name for name in ("one", "two")]
        for i, run in enumerate(runs):
            run.mkdir()
            (run / "scientific.json").write_text(json.dumps(self.data), encoding="utf-8")
            receipt = {"prompt": "Analyze " + str(run), "engine_sha256": {"a.py": "a" * 64},
                       "python": {"implementation": "CPython", "version": "3.12.5"},
                       "reader_dlls": {"s": {"DAC": {"sha256": str(i) * 64}}}}
            (run / "run_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        paths = [run / "scientific.json" for run in runs]
        result = scientific_diff(*paths)
        self.assertEqual(result["exit_code"], 0)
        diagnostic = result["receipt_diagnostics"]
        self.assertEqual(diagnostic["prompt"], "different")
        self.assertEqual(diagnostic["reader_dlls"], "different")
        self.assertEqual(diagnostic["engine_sha256"], "equal")
        self.assertEqual(diagnostic["python"], "equal")
        self.assertEqual(diagnostic["software"], "not_recorded")
        (runs[0] / "run_receipt.json").write_text("not json", encoding="utf-8")
        result = scientific_diff(*paths)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["receipt_diagnostics"]["reference_receipt"], "invalid")
        self.assertEqual(result["receipt_diagnostics"]["reader_dlls"], "not_recorded")
        self.assertEqual(scientific_diff(*runs)["exit_code"], 2)

    def test_incomplete_injection_coverage_cannot_be_declared_complete(self):
        self.data["samples"].append({"injection_id": "missing-input"})
        self.a.write_text(json.dumps(self.data), encoding="utf-8")
        result = scientific_diff(self.a, self.a)
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("source digest", result["reference_error"])

    def test_incomplete_or_missing_both_sides_cannot_pass(self):
        for status in ("partial", "needs_information", "failed"):
            self.data["status"] = status
            self.b.write_text(json.dumps(self.data), encoding="utf-8")
            result = scientific_diff(self.b, self.b)
            self.assertTrue(result["scientific_values_equal"])
            self.assertEqual(result["exit_code"], 2)
        self.data.pop("inputs")
        self.b.write_text(json.dumps(self.data), encoding="utf-8")
        self.assertEqual(scientific_diff(self.b, self.b)["exit_code"], 2)
        missing = self.a.with_name("absent.json")
        result = scientific_diff(missing, missing)
        self.assertIsNone(result["scientific_values_equal"])
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["comparison_status"], "invalid")


class CrossMachineCompareTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runs = [Path(temp.name) / n for n in ("one", "two")]
        sample = {"injection_id": "s", "sample_id": "s", "reaction_id": "r", "method_id": "m", "conditions": {}}
        candidate_sample = dict(sample, status="no_qualifying_pair", paired_group_ids=[], ambiguous_observation_ids=[],
                                target_statuses={"P": "no_qualifying_pair"})
        self.record = {"schema": "uplc-first-analysis-v1", "status": "partial", "task": ["known_target"],
                       "samples": [sample], "inputs": [{"injection_id": "s", "source_sha256": "a" * 64}],
                       "observations": [], "tracking": {}, "target_screen": {"targets": [{"status": "needs_information"}]},
                       "selection": [], "limitations": ["no reference standard"], "failures": [],
                       "candidate_comparison": {"protocol": "dual-polarity-candidates-v1", "status": "evaluated",
                                                "parameters": {"pair_rt_min": .01}, "groups": [], "samples": [candidate_sample],
                                                "summary": {"injections": 1, "paired_injections": 0, "peak_groups": 0,
                                                            "comparable_groups": 0}}}
        self.fields = [{"tasks": ["known_target"], "samples": [dict(sample, format="raw")]} for _ in self.runs]
        self.receipts = [{"machine_id": c * 64, "run_id": str(uuid4()), "prompt": "screen targets",
                          "software": {"numpy": "test", "scipy": "test"},
                          "python": {"implementation": "CPython", "version": "3.11"},
                          "reader_dlls": {"s": {"DAC": {"sha256": "b" * 64}}},
                          "engine_sha256": {"first_analysis.py": "d" * 64}, "raw_sources": {"s": "a" * 64}}
                         for c in ("1", "2")]
        for i, run in enumerate(self.runs):
            run.mkdir()
            self.write_run(i)

    def write_run(self, i, data=None):
        data = self.record if data is None else data
        directory = self.runs[i]
        encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        (directory / "scientific.json").write_bytes(encoded)
        review = {"schema": "uplc-input-review-v1", "prompt": self.receipts[i]["prompt"], "fields": self.fields[i],
                  "method_input_sha256": record_digest(self.fields[i])}
        (directory / "input_review.json").write_text(json.dumps(review), encoding="utf-8")
        receipt = dict(self.receipts[i], scientific_sha256=hashlib.sha256(encoded).hexdigest(),
                       method_input_sha256=review["method_input_sha256"])
        (directory / "run_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        for name in (BOOK_NAME, SUMMARY_NAME):
            (directory / name).unlink(missing_ok=True)
        write_candidate_delivery(directory, data, language=("en", "zh")[i])

    def test_complete_candidate_scope_with_missing_reference_and_distinct_delivery_languages(self):
        command = [sys.executable, "-B", str(SCRIPTS / "compare_runs.py"), "--cross-machine", *map(str, self.runs)]
        result = json.loads(subprocess.run(command, capture_output=True, check=True).stdout)
        self.assertEqual((result["status"], result["exit_code"], result["scope"]), ("verified", 0, "candidate_comparison"))
        self.assertEqual(result["reference"]["scientific_status"], "partial")
        self.assertEqual(result["comparison"]["target_screen_statuses"], {"needs_information": 1})
        self.assertIn("chemical identity", result["outside_scope"])

    def test_v2_coverage_only_is_explicit_and_old_protocols_cannot_mix(self):
        data = deepcopy(self.record)
        candidate = data["candidate_comparison"]
        candidate.update(protocol="dual-polarity-candidates-v2", single_polarity_groups=[])
        candidate["summary"].update(single_polarity_groups=0, recurring_single_polarity_groups=0)
        status = "target_not_sampled"
        candidate["samples"][0].update(status=status, target_statuses={"P": status}, sampling_evidence={"P": {
            side: {"status": status, "channel_ids": [side], "segment_counts": {"channel_not_sampled": 1}}
            for side in ("positive", "negative")}})
        self.write_run(1, data)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "method_mismatch")
        self.write_run(0, data)
        result = cross_machine_diff(*self.runs)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["comparison"]["sampling_scope"], "coverage_only_no_scoreable_target_channels")
        candidate.update(protocol="dual-polarity-candidates-v3")
        candidate["parameters"]["min_leader_fold"] = 2.5
        self.write_run(1, data)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "method_mismatch")
        self.write_run(0, data)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "verified")
        candidate["parameters"]["min_leader_fold"] = None
        self.write_run(1, data)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "method_mismatch")
        candidate["samples"][0]["sampling_evidence"].clear()
        self.write_run(1, data)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "unverified")

    def test_same_host_or_duplicate_run_and_missing_raw_reads_are_unverified(self):
        for field, value in (("machine_id", self.receipts[0]["machine_id"]), ("run_id", self.receipts[0]["run_id"]),
                             ("raw_sources", {})):
            with self.subTest(field=field):
                original = self.receipts[1][field]
                self.receipts[1][field] = value
                self.write_run(1)
                self.assertEqual(cross_machine_diff(*self.runs)["status"], "unverified")
                self.receipts[1][field] = original
        (self.runs[1] / "run_receipt.json").unlink()
        self.assertEqual(cross_machine_diff(*self.runs)["exit_code"], 2)

    def test_raw_and_method_mismatch_are_not_conclusion_differences(self):
        self.fields[1]["units"] = "mV"
        self.write_run(1)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "method_mismatch")
        self.receipts[1]["raw_sources"]["s"] = "f" * 64
        changed = deepcopy(self.record)
        changed["inputs"][0]["source_sha256"] = "f" * 64
        self.write_run(1, changed)
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "source_mismatch")

    def test_independent_directory_comparison_verifies_saved_evidence(self):
        record = dict(self.record, status="complete")
        for i in range(2):
            self.write_run(i, record)
        self.assertEqual(scientific_diff(*self.runs)["exit_code"], 0)
        self.assertEqual(scientific_diff(self.runs[0], self.runs[0])["exit_code"], 2)
        self.fields[1]["units"] = "mV"
        self.write_run(1, record)
        result = scientific_diff(*self.runs)
        self.assertTrue(result["scientific_values_equal"])
        self.assertEqual(result["method_difference"], "method_input_sha256")
        self.assertEqual(result["exit_code"], 2)
        self.fields[1].pop("units")
        self.write_run(1, record)
        review_path = self.runs[1] / "input_review.json"
        review = json.loads(review_path.read_text())
        review["fields"]["samples"][0]["method_id"] = "different"
        review_path.write_text(json.dumps(review), encoding="utf-8")
        self.assertIn("method fingerprint", scientific_diff(*self.runs)["comparison_error"])
        self.assertEqual(cross_machine_diff(*self.runs)["status"], "unverified")
        for run in self.runs:
            (run / "scientific.json").write_text(json.dumps(dict(record, selection=["changed"])), encoding="utf-8")
        result = scientific_diff(*self.runs)
        self.assertTrue(result["scientific_values_equal"])
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("digest mismatch", result["comparison_error"])

    def test_each_delivered_file_is_verified_against_its_own_run(self):
        record = dict(self.record, status="complete")
        for i, run in enumerate(self.runs):
            self.write_run(i, record)
            (run / "batch.json").write_text(json.dumps(self.fields[i]), encoding="utf-8")
            receipt_path = run / "run_receipt.json"
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            receipt["artifacts_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                            for p in run.iterdir() if p != receipt_path}
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertNotEqual((self.runs[0] / SUMMARY_NAME).read_bytes(), (self.runs[1] / SUMMARY_NAME).read_bytes())
        self.assertEqual(scientific_diff(*self.runs)["exit_code"], 0)
        (self.runs[1] / SUMMARY_NAME).write_text("modified", encoding="utf-8")
        self.assertIn("hash mismatch for " + SUMMARY_NAME, scientific_diff(*self.runs)["comparison_error"])
        (self.runs[1] / SUMMARY_NAME).unlink()
        self.assertIn("missing " + SUMMARY_NAME, scientific_diff(*self.runs)["comparison_error"])
        del receipt["artifacts_sha256"]["batch.json"]
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertIn("invalid run artifact map", scientific_diff(*self.runs)["comparison_error"])

    def test_incomplete_coverage_and_mismatched_conclusions(self):
        for status, expected in (("missing_target_channel", "unverified"), ("ambiguous_pair", "conclusions_differ")):
            changed = deepcopy(self.record)
            row = changed["candidate_comparison"]["samples"][0]
            row.update(status=status, target_statuses={"P": status})
            self.write_run(1, changed)
            result = cross_machine_diff(*self.runs)
            self.assertEqual(result["status"], expected)
            if expected == "conclusions_differ":
                self.assertEqual(result["exit_code"], 1)

    def test_unbound_record_and_changed_report_or_workbook_cannot_pass(self):
        from openpyxl import load_workbook
        run = self.runs[1]
        (run / SUMMARY_NAME).write_text("changed conclusion", encoding="utf-8")
        self.assertIn(SUMMARY_NAME, cross_machine_diff(*self.runs)["comparison_error"])
        self.write_run(1)
        book = load_workbook(run / BOOK_NAME)
        book.worksheets[1]["D2"] = "changed status"
        book.save(run / BOOK_NAME)
        book.close()
        self.assertIn("D2", cross_machine_diff(*self.runs)["comparison_error"])
        (run / "scientific.json").write_text(json.dumps(dict(self.record, selection=["changed"])), encoding="utf-8")
        self.assertIn("digest mismatch", cross_machine_diff(*self.runs)["comparison_error"])

    def test_published_peak_boundaries_must_agree_across_machines(self):
        data = deepcopy(self.record)
        candidate = data["candidate_comparison"]
        candidate["samples"][0].update(status="paired_candidate", paired_group_ids=["g"],
                                        target_statuses={"P": "paired_candidate"})
        candidate["summary"].update(paired_injections=1, peak_groups=1)
        member = {"injection_id": "s", "issues": []}
        for side in ("positive", "negative"):
            member.update({side + "_observation_id": side, side + "_response": 2.,
                           side + "_basis": "raw_area", side + "_normalizer_id": None})
            data["observations"].append({"injection_id": "s", "observation_id": side, "rt_min": 1.,
                                         "left_rt_min": .98, "right_rt_min": 1.02, "area": 2.})
        candidate["groups"] = [{"group_id": "g", "reaction_id": "r", "method_id": "m", "target_id": "P",
                                "positive_mz": 201., "negative_mz": 199., "blank_observation_ids": [],
                                "rt_min": 1., "status": "single_injection", "preferred_injection_id": None,
                                "members": [member], "comparisons": []}]
        self.write_run(0, data)
        data["observations"][0]["left_rt_min"] = .97
        self.write_run(1, data)
        result = cross_machine_diff(*self.runs)
        self.assertEqual(result["status"], "conclusions_differ")
        self.assertIn("$.published_tables", result["first_difference"])


if __name__ == "__main__":
    unittest.main()
