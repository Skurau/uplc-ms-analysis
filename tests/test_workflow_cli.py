"""Exercise the public round lifecycle with synthetic RAW bytes and a simulated reader."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from compare_runs import whole_workflow_diff
from first_analysis import main


def run(source, destination, machine, *arguments):
    with patch.object(sys, "argv", ["first_analysis", str(source), "--out", str(destination), *arguments]), \
            patch("first_analysis.machine_id", return_value=machine), contextlib.redirect_stdout(io.StringIO()):
        return main()


class IndependentWorkflowCLITests(unittest.TestCase):
    def test_two_independent_intakes_clarification_and_full_analysis(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "A"
            raw = src / "I01.raw"
            raw.mkdir(parents=True)
            (raw / "synthetic.dat").write_bytes(b"synthetic acquisition")
            manifest = {"layout": "individual", "functions": [{"function": 1, "detector": "UV", "wavelengths_nm": [254]}],
                        "samples": [{"injection_id": "I01", "sample_id": "S1", "data_file": "I01.raw",
                                     "method_id": "LC1", "role": "reaction"}]}
            (src / "batch.json").write_text(json.dumps(manifest), encoding="utf-8")
            shutil.copytree(src, root / "B")
            answer = root / "reply.txt"
            answer.write_text("追踪未知峰。", encoding="utf-8")
            pending, complete = [], []

            def fake_reader(source, workspace):
                self.assertEqual((source / "synthetic.dat").read_bytes(), b"synthetic acquisition")
                workspace.mkdir()
                path = workspace / "trace.json"
                path.write_text(json.dumps({"reader_dlls": {"DAC": {"sha256": "f" * 64}},
                    "functions": [{"function": 1, "type": "Diode Array", "scans": 80}],
                    "curves": [{"function": 1, "channel": 254, "times": [i / 100 for i in range(80)],
                                "signal": [max(0, 10 - abs(i - 30)) for i in range(80)]}]}))
                return path, None

            for key, machine in (("A", "a" * 64), ("B", "b" * 64)):
                source = root / key
                review = root / (key + "-preflight")
                final = root / (key + "-final")
                with patch("first_analysis.read_raw", side_effect=AssertionError("premature reading")):
                    self.assertEqual(run(source, review, machine, "--whole-workflow", "--prepare-only",
                                         "--prompt", "分析这批"), 2)
                self.assertFalse((review / "scientific.json").exists())
                with patch("first_analysis.read_raw", side_effect=fake_reader):
                    self.assertEqual(run(source, final, machine, "--previous-round", str(review),
                                         "--answer-file", str(answer)), 0)
                history = json.loads((final / "workflow_history.json").read_text("utf-8"))
                self.assertEqual([r["review"]["status"] for r in history["rounds"]], ["needs_information", "ready"])
                self.assertEqual(history["rounds"][-1]["answer"], "追踪未知峰。")
                self.assertTrue(json.loads((final / "scientific.json").read_text("utf-8"))["observations"])
                pending.append(review)
                complete.append(final)
            self.assertEqual(whole_workflow_diff(*pending)["status"], "needs_information")
            checked = whole_workflow_diff(*complete)
            self.assertEqual((checked["exit_code"], checked["status"]), (0, "verified"), checked)
            self.assertEqual(whole_workflow_diff(complete[0], complete[0])["exit_code"], 2)
