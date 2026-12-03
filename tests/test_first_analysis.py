import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class IndependentFirstAnalysisTests(unittest.TestCase):
    def test_two_roots_select_the_same_channel_peaks_and_samples(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "instrument"
            source.mkdir()
            samples = []
            for name, product, standard in [("ref", 4, 0), ("is", 0, 3), ("a", 2, 3), ("b", 6, 3)]:
                path = source / (name + ".csv")
                with path.open("w", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["channel_id", "detector", "rt_min", "intensity", "wavelength_nm"])
                    for i in range(101):
                        signal = product * max(0, 5 - abs(i-25)) + standard * max(0, 4-abs(i-75))
                        writer.writerow(["PDA:270", "UV", i / 100, signal, 270])
                row = {"sample_id": name, "injection_id": name, "data_file": path.name, "method_id": "LC"}
                if name in {"ref", "is"}:
                    row.update(role="standard", reference_for=[{"target_id": "P", "component":
                               "product" if name == "ref" else "internal_standard"}])
                else:
                    row.update(reaction_id="r", conditions={"temperature_C": 40 if name == "a" else 80})
                samples.append(row)
            batch = {"task": "known_target", "format": "trace_csv", "layout": "individual", "samples": samples,
                     "reactions": {"r": {"product": {"structure_ref": "P"}, "substrates": [{"structure_ref": "S"}],
                                         "internal_standard": {"status": "used", "name": "IS"}}}}
            (source / "batch.json").write_text(json.dumps(batch), encoding="utf-8")
            other = root / "other"
            shutil.copytree(source, other)
            batch["samples"].reverse()
            (other / "batch.json").write_text(json.dumps(batch), encoding="utf-8")
            request = "比较已知产物的响应，推荐 2 管样品做核磁定量"
            for folder, destination in [(source, "one"), (other, "two")]:
                subprocess.run([sys.executable, "-B", str(SCRIPTS / "first_analysis.py"), str(folder),
                                "--prompt", request, "--out", str(root / destination)], check=True, capture_output=True)
            comparison = subprocess.run([sys.executable, "-B", str(SCRIPTS / "compare_runs.py"), "--scientific",
                                         str(root / "one"), str(root / "two")], check=True, capture_output=True)
            self.assertTrue(json.loads(comparison.stdout)["scientific_values_equal"])
            result = json.loads((root / "one" / "scientific.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "complete")
            target, = result["target_screen"]["targets"]
            self.assertEqual([row["injection_id"] for row in target["ranking"]], ["b", "a"])
            self.assertEqual(len(result["selection"]["selected"]), 2)
