import contextlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from first_analysis import main


def run_cli(source, out, *arguments):
    args = ["first_analysis", str(source), "--out", str(out), *arguments]
    with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
        return main()


class BatchWorkflowTests(unittest.TestCase):
    def test_clarify_complete_and_rerun_from_final_artifacts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "I01.csv"
            trace.write_text("channel_id,detector,rt_min,intensity,wavelength_nm\n" + "".join(
                f"UV,UV,{i / 100},{max(0, 7 - abs(i - 25))},254\n" for i in range(75)))
            before = trace.read_bytes()
            pending, first, second = (root / name for name in ("pending", "first", "second"))
            with patch("first_analysis.analyze", side_effect=AssertionError("premature analysis")):
                self.assertEqual(run_cli(trace, pending, "--prompt", "分析这批"), 2)
            self.assertEqual({p.name for p in pending.iterdir()}, {"batch.json", "input_review.json"})
            self.assertIn("clarification", json.loads((pending / "input_review.json").read_text("utf-8")))
            evidence = root / "answers.json"
            evidence.write_text(json.dumps([{"injection_id": "I01", "source": "operator reply",
                "quote": "I01 is a reaction injection acquired with LC1",
                "values": {"role": "reaction", "method_id": "LC1"}}]))
            self.assertEqual(run_cli(pending / "batch.json", first, "--prompt", "追踪未知峰，用中文输出。",
                                     "--evidence", str(evidence)), 0)
            self.assertEqual(run_cli(first, second, "--rerun"), 0)
            self.assertEqual((first / "scientific.json").read_bytes(), (second / "scientific.json").read_bytes())
            self.assertEqual((first / "tracking_report.md").read_bytes(), (second / "tracking_report.md").read_bytes())
            receipt = json.loads((second / "run_receipt.json").read_text("utf-8"))
            self.assertEqual(receipt["language"], "zh")
            self.assertEqual(set(receipt["artifacts_sha256"]), {p.name for p in second.iterdir()} - {"run_receipt.json"})
            replay_review = json.loads((second / "input_review.json").read_text("utf-8"))
            self.assertTrue(any(f["source"] == "operator reply" for f in replay_review["facts"]))
            self.assertEqual(before, trace.read_bytes())
            self.assertEqual({p.name for p in root.iterdir()}, {"I01.csv", "answers.json", "pending", "first", "second"})
            # A fresh rerun uses the source data and surfaces changes in the measured trace.
            trace.write_bytes(before.replace(b",7,254", b",9,254"))
            self.assertEqual(run_cli(first, root / "changed", "--rerun"), 1)

    def test_ambiguous_input_and_failed_delivery_leave_no_scientific_output(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "batch.json"
            source.write_text('{"samples":[],"samples":[]}')
            pending = root / "pending"
            self.assertEqual(run_cli(source, pending, "--prompt", "追踪未知峰"), 2)
            self.assertEqual([p.name for p in pending.iterdir()], ["input_review.json"])
            self.assertIn("Duplicate", json.loads((pending / "input_review.json").read_text("utf-8"))["clarification"])
            trace = root / "I01.csv"
            trace.write_text("channel_id,detector,rt_min,intensity,wavelength_nm\n" + "".join(
                f"UV,UV,{i / 100},{max(0, 5 - abs(i - 25))},254\n" for i in range(60)))
            source.write_text(json.dumps({"layout": "individual", "task": "feature_tracking", "samples": [
                {"injection_id": "I01", "sample_id": "S", "data_file": trace.name, "method_id": "LC1"}]}))
            original = set(root.iterdir())
            with patch("check_delivery.tracking_report", side_effect=ValueError("report failed")), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                run_cli(source, root / "failed", "--prompt", "追踪未知峰")
            self.assertEqual(set(root.iterdir()), original)
