import csv
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from extract_features import extract
from screen_targets import screen


class TargetScreenTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        samples = []
        for injection, amount, level in [("p", 5, 0), ("is", 0, 7), ("s2", 4, 4), ("s1", 2, 4)]:
            filename = injection + ".csv"
            sample = {"sample_id": injection, "injection_id": injection, "data_file": filename,
                      "method_id": "m", "reaction_id": "r"}
            if injection in ("p", "is"):
                sample.update(role="standard", reference_for=[{
                    "target_id": "X", "component": "product" if injection == "p" else "internal_standard"}])
            else:
                sample["conditions"] = {"temperature_C": 50 if injection == "s1" else 80}
            samples.append(sample)
            with (root / filename).open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["channel_id", "detector", "timebase", "wavelength_nm", "rt_min", "intensity"])
                for wavelength, gain_p, gain_is in [(250, 3, 1), (270, 2, 2), (300, 1, 3)]:
                    for i in range(101):
                        y = (amount * gain_p * max(0, 4 - abs(i - 32)) +
                             level * gain_is * max(0, 4 - abs(i - 68)))
                        writer.writerow([str(wavelength), "UV", "PDA", wavelength, i / 100, y])
        self.batch = {"format": "trace_csv", "samples": samples}
        self.data = extract(self.batch, root)
        self.assertFalse(self.data["failures"])

    def test_reference_selection_and_order_invariance(self):
        result = screen(self.data, self.batch)
        target, = result["targets"]
        self.assertEqual(target["wavelength_nm"], 270)
        self.assertEqual([r["injection_id"] for r in target["ranking"]], ["s2", "s1"])
        self.assertEqual([r["rank"] for r in target["ranking"]], [1, 2])
        self.assertEqual(len(target["pairs"]), 1)
        self.assertAlmostEqual(target["pairs"][0]["fold_change"], 2)
        self.data["observations"].reverse()
        self.batch["samples"].reverse()
        self.assertEqual(screen(self.data, self.batch), result)

    def test_no_registered_reference_and_ambiguous_reference(self):
        self.batch["samples"][0].pop("reference_for")
        target, = screen(self.data, self.batch)["targets"]
        self.assertEqual(target["reference_status"]["product"], "reference_not_registered")
        self.assertFalse(target["ranking"])
        self.batch["samples"][1].pop("reference_for")
        self.batch["targets"] = ["legacy"]
        self.assertEqual(screen(self.data, self.batch)["status"], "no_registered_targets")
        self.batch["reference_targets"] = [{"target_id": "X", "method_id": "m", "identity_status": "candidate",
                                           "product": {"reference_injection_id": "p"},
                                           "internal_standard": {"reference_injection_id": "is"}}]
        p = next(o for o in self.data["observations"] if o["injection_id"] == "p")
        self.data["observations"].append({**p, "rt_min": .8, "observation_id": "extra"})
        target, = screen(self.data, self.batch)["targets"]
        self.assertEqual(target["reference_status"]["product"], "ambiguous_reference_without_window")
        self.batch["reference_targets"][0]["product"]["uv_window_min"] = [.30, .34]
        self.assertEqual(screen(self.data, self.batch)["targets"][0]["status"], "screened")
        self.batch["reference_targets"][0]["product"]["reference_injection_id"] = "s1"
        self.assertFalse(screen(self.data, self.batch)["targets"][0]["ranking"])

    def test_qc_and_missing_coverage_remain_distinct(self):
        peaks = self.data["observations"]
        p = next(o for o in peaks if o["injection_id"] == "s1" and o["channel_id"] == "270")
        peaks.append({**p, "rt_min": p["rt_min"] + .01, "observation_id": "competing"})
        self.data["observations"] = [o for o in peaks if o["injection_id"] != "s2"]
        rows = screen(self.data, self.batch)["targets"][0]["rows"]
        self.assertEqual([r["product_status"] for r in rows], ["ambiguous_peak", "no_matched_peak"])
        self.assertTrue(all(r["response"] is None for r in rows))
        self.data["coverage"] = [c for c in self.data["coverage"] if c["injection_id"] != "s2"]
        self.assertEqual(screen(self.data, self.batch)["targets"][0]["rows"][1]["product_status"],
                         "insufficient_coverage")

    def test_registered_chemical_identities_and_multi_target_scope(self):
        for s, identity in zip(self.batch["samples"], ["acid", "calibrant"]):
            s.pop("reference_for")
            s["reference_compound"] = {"compound_id": identity}
        reaction = {"product": {"formula": "C2H4O2", "compound_id": "acid"},
                    "internal_standard": {"name": "ref", "compound_id": "calibrant", "status": "used"}}
        self.batch["reactions"] = {"r": reaction, "other": {**reaction, "product": {"formula": "C2H4O2"}}}
        self.batch["samples"][-1]["reaction_id"] = "other"
        other, matched = screen(self.data, self.batch)["targets"]
        self.assertEqual(other["reference_status"]["product"], "reference_not_registered")
        self.assertEqual([r["injection_id"] for r in matched["ranking"]], ["s2"])


if __name__ == "__main__":
    unittest.main()
