import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from compare_runs import scientific_diff


class ScientificCompareTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a = Path(temp.name) / "scientific.json"
        self.b = Path(temp.name) / "b.json"
        self.data = {"schema": "uplc-first-analysis-v1", "task": "known_target", "status": "complete",
                     "inputs": [{"sha256": "a" * 64}], "samples": [{"injection_id": "s"}],
                     "observations": {"peaks": [{"area": 1.0}]}, "tracking": {},
                     "target_screen": {}, "selection": [], "limitations": []}
        self.a.write_text(json.dumps(self.data), encoding="utf-8")

    def test_cli_directory_and_key_order(self):
        self.b.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8-sig")
        cli = subprocess.run([sys.executable, "-B", str(SCRIPTS / "compare_runs.py"), "--scientific",
                              str(self.a.parent), str(self.b)], capture_output=True, check=True)
        result = json.loads(cli.stdout)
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

    def test_receipt_diagnostics_are_separate_from_science(self):
        runs = [self.a.parent / name for name in ("one", "two")]
        for i, run in enumerate(runs):
            run.mkdir()
            (run / "scientific.json").write_text(json.dumps(self.data), encoding="utf-8")
            receipt = {"prompt": "Analyze " + str(run), "engine_sha256": {"a.py": "a" * 64},
                       "python": {"implementation": "CPython", "version": "3.12.5"},
                       "reader_dlls": {"s": {"DAC": {"sha256": str(i) * 64}}}}
            (run / "run_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        result = scientific_diff(*runs)
        self.assertEqual(result["exit_code"], 0)
        diagnostic = result["receipt_diagnostics"]
        self.assertEqual(diagnostic["prompt"], "different")
        self.assertEqual(diagnostic["reader_dlls"], "different")
        self.assertEqual(diagnostic["engine_sha256"], "equal")
        self.assertEqual(diagnostic["python"], "equal")
        self.assertEqual(diagnostic["software"], "not_recorded")
        (runs[0] / "run_receipt.json").write_text("not json", encoding="utf-8")
        result = scientific_diff(*runs)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["receipt_diagnostics"]["reference_receipt"], "invalid")
        self.assertEqual(result["receipt_diagnostics"]["reader_dlls"], "not_recorded")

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


if __name__ == "__main__":
    unittest.main()
