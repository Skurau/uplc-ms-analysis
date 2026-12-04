import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_inputs import inspect


class TaskInputs(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        example = ROOT / "references" / "tracking-manifest.example.json"
        self.batch = json.loads(example.read_text(encoding="utf-8"))
        (self.base / "data").mkdir()
        for sample in self.batch["samples"]:
            (self.base / sample["data_file"]).touch()

    def test_old_manifest_keeps_target_requirements(self):
        example = ROOT / "references" / "input-manifest.example.json"
        batch = json.loads(example.read_text(encoding="utf-8"))
        (self.base / batch["samples"][0]["data_file"]).mkdir()
        self.assertEqual(inspect(batch, self.base)["missing"][0]["item"], "task")
        batch["task"] = "known_target"
        self.assertEqual(inspect(batch, self.base)["missing"], [])
        del batch["reactions"]["R01"]["product"]
        batch["task"] = "known_target"
        self.assertEqual([m["item"] for m in inspect(batch, self.base)["missing"]],
                         ["product_identity"])

    def test_cli_waits_for_purpose_then_accepts_the_answer(self):
        self.batch.pop("task")
        manifest = self.base / "batch.json"
        command = [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/check_inputs.py"),
                   str(manifest)]
        for task in (None, "feature_tracking", "structure_hypothesis"):
            with self.subTest(task=task):
                if task:
                    self.batch["task"] = task
                manifest.write_text(json.dumps(self.batch), encoding="utf-8")
                run = subprocess.run(command, capture_output=True, encoding="utf-8")
                result = json.loads(run.stdout)
                if task:
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(result["task"], task)
                    self.assertEqual(result["eligible_injections"], ["I01", "I02", "BL01"])
                else:
                    self.assertEqual(run.returncode, 1)
                    self.assertEqual(result["status"], "needs_clarification")
                    self.assertEqual(result["eligible_injections"], [])
                    self.assertEqual([m["item"] for m in result["missing"]], ["task"])
                    self.assertIn("？", result["missing"][0]["action"])

    def test_unrelated_target_does_not_resolve_an_empty_task(self):
        self.batch["task"] = " "
        self.batch["reactions"]["unused"] = {"product": {"formula": "C2H6O"}}
        self.assertEqual(inspect(self.batch, self.base)["status"], "needs_clarification")

    def test_reader_notice_only_for_injections_requiring_raw_access(self):
        a, b, other = self.batch["samples"]
        for sample in (a, b):
            sample["data_file"] = sample["injection_id"] + ".RAW"
            (self.base / sample["data_file"]).mkdir()
        other["data_file"] = "sample.wiff"
        (self.base / other["data_file"]).touch()
        with patch.dict(sys.modules, {"winreg": None}):
            result = inspect(self.batch, self.base)
        notices = [m for m in result["limitations"] if m["item"] == "vendor_reader"]
        self.assertEqual([m["scope"]["sample_numbers"] for m in notices], [[1, 2], [3]])
        self.assertIn("MassLynx", notices[0]["action"])
        self.assertIn("当前环境无法调用", notices[0]["action"])
        self.assertNotIn("MassLynx", notices[1]["action"])
        for sample in self.batch["samples"]:
            sample["path"] = sample["injection_id"] + ".csv"
            (self.base / sample["path"]).touch()
        with patch("check_inputs.waters_dac_notice") as probe:
            result = inspect(self.batch, self.base)
            probe.assert_not_called()
        self.assertFalse(any(m["item"] == "vendor_reader" for m in result["limitations"]))
        a["path"] = "not-exported.csv"
        result = inspect(self.batch, self.base)
        self.assertEqual([m["item"] for m in result["missing"]], ["export_path"])
        self.assertEqual([m["scope"]["sample_numbers"] for m in result["limitations"]
                          if m["item"] == "vendor_reader"], [[1]])
        self.assertEqual(result["missing"][0]["scope"], {"sample_numbers": [1]})
        self.assertNotIn(a["path"], result["missing"][0]["action"])

    def test_unregistered_waters_dac_has_actionable_notice(self):
        from check_inputs import waters_dac_notice
        from unittest.mock import MagicMock
        registry = MagicMock()
        registry.OpenKey.side_effect = FileNotFoundError
        with patch.dict(sys.modules, {"winreg": registry}):
            self.assertIn("未检测到", waters_dac_notice())
        self.assertEqual(registry.OpenKey.call_count, 2)

    def test_accessible_numeric_export_suffices_when_original_is_offline(self):
        sample = self.batch["samples"][0]
        sample["path"] = sample["data_file"]
        sample["data_file"] = "offline.raw"
        result = inspect(self.batch, self.base)
        self.assertEqual(result["missing"], [])
        self.assertIn("I01", result["eligible_injections"])
        self.assertIn("source_offline", [m["item"] for m in result["limitations"]])
        sample["path"] = "data"
        result = inspect(self.batch, self.base)
        self.assertNotIn("I01", result["eligible_injections"])
        self.assertIn("export_path", [m["item"] for m in result["missing"]])

    def test_missing_declared_profile_blocks_the_whole_batch(self):
        sample = self.batch["samples"][0]
        sample.update(format="dac", profile="data/missing.bin")
        result = inspect(self.batch, self.base)
        self.assertIn("profile", [m["item"] for m in result["missing"]])
        self.assertEqual(result["eligible_injections"], [])

    def test_missing_chemistry_limits_only_structure_inference(self):
        self.batch["reactions"] = {}
        self.batch["samples"][0].pop("conditions")
        for task in ("feature_tracking", "structure_hypothesis"):
            with self.subTest(task=task):
                self.batch["task"] = task
                result = inspect(self.batch, self.base)
                self.assertEqual([m["item"] for m in result["missing"]],
                                 ["substrates", "substrates"] if task == "structure_hypothesis" else [])
                self.assertEqual(result["eligible_injections"], [] if task == "structure_hypothesis" else ["I01", "I02", "BL01"])
                limits = [m["item"] for m in result["limitations"]]
                self.assertIn("conditions", limits)

    def test_missing_or_duplicate_source_holds_the_batch(self):
        a, b, blank = self.batch["samples"]
        b["data_file"] = a["data_file"]
        result = inspect(self.batch, self.base)
        self.assertEqual(result["eligible_injections"], [])
        self.assertIn("duplicate_source", [m["item"] for m in result["missing"]])
        b["data_file"] = "absent.csv"
        result = inspect(self.batch, self.base)
        self.assertEqual(result["eligible_injections"], [])
        self.assertIn("data_file", [m["item"] for m in result["missing"]])

    def test_different_exports_cannot_relabel_one_offline_raw_as_two_injections(self):
        for sample in self.batch["samples"][:2]:
            sample.update(path=sample["data_file"], data_file="offline.raw")
        result = inspect(self.batch, self.base)
        self.assertEqual(result["eligible_injections"], [])
        self.assertEqual([m["item"] for m in result["missing"]], ["duplicate_source"])

    def test_off_plate_reference_does_not_require_a_well(self):
        self.batch["layout"] = "plate"
        for well, sample in zip(("A1", "A2"), self.batch["samples"]):
            sample.update(plate_id="P1", well=well)
        self.assertFalse(inspect(self.batch, self.base)["missing"])

    def test_unknown_task_is_not_treated_as_target_analysis(self):
        self.batch["task"] = "typo"
        with self.assertRaises(ValueError):
            inspect(self.batch, self.base)


if __name__ == "__main__":
    unittest.main()
