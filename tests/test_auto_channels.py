import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from acquisition_channels import auto_functions


class AutoChannelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.meta = Path(temp.name) / "channels.json"
        self.profile = Path(temp.name) / "scans.bin"
        self.flags = Path(temp.name) / "scans.bin.csv"
        self.doc = {"instrument": "ACQ-SQD2#example", "functions": [
            {"function": 1, "type": "Scan", "polarity": "-", "scans": 3},
            {"function": 2, "type": "Diode Array", "scans": 3}]}
        self.meta.write_text(json.dumps(self.doc))
        self.flags.write_text("function,scan,continuum\n1,1,1\n1,2,1\n1,3,1\n")
        with self.profile.open("wb") as out:
            for fn, axis, magnitudes in [(1, [91, 92, 93, 94, 95], [1, 4, 4, 2, 2]),
                                         (2, [250.1, 254.1, 260.1], [1, 1, 1])]:
                for i in (1, 2, 3):
                    out.write(struct.pack("<iifi", fn, i, i / 10, len(axis)))
                    out.write(np.array(axis, dtype="<f4").tobytes())
                    out.write((np.array(magnitudes, dtype="<f4") * i).tobytes())

    def test_full_scan_dynamic_range_and_nominal_ties(self):
        automatic, _ = auto_functions(self.meta, self.profile, {}, {})
        self.assertEqual(["UV"], [f["detector"] for f in automatic])
        choice, limitations = auto_functions(self.meta, self.profile, {"representative_ions_confirmed": True}, {})
        self.assertEqual([92, 93, 94], choice[0]["masses"])
        self.assertEqual("-", choice[0]["polarity"])
        self.assertEqual([254], choice[1]["wavelengths_nm"])
        self.assertTrue(any("representative nominal" in note for note in limitations))
        self.assertEqual([[91, 91], [95, 95]], choice[0]["search_scope"]["unsearched_nominal_intervals"])
        mixed = {"representative_ions_confirmed": True, "targets": [{"nominal_mz": 91, "polarity": "-"}]}
        choice, _ = auto_functions(self.meta, self.profile, mixed, {})
        scope = choice[0]["search_scope"]
        self.assertEqual((scope["registered_mz"], scope["representative_mz"]), ([91], [92, 93, 94]))
        self.assertEqual(scope["unsearched_nominal_intervals"], [[95, 95]])

    def test_no_scope_stops_before_extraction_and_panel_report_leads_with_exclusions(self):
        from first_analysis import analyze, prepare_inputs
        from check_delivery import tracking_report
        from unittest.mock import patch
        manifest = self.meta.parent / "batch.json"
        batch = {"layout": "individual", "task": "feature_tracking", "samples": [
            {"sample_id": "S", "injection_id": "I", "method_id": "LC", "format": "dac",
             "data_file": self.meta.name, "profile": self.profile.name}]}
        manifest.write_text(json.dumps(batch))
        result = prepare_inputs(manifest, "追踪未知峰")
        self.assertIn("discover_nominal", result[2]["clarification"])
        with patch("first_analysis.prepare_sample", side_effect=AssertionError("unscoped analysis")):
            science, _ = analyze(manifest, "追踪未知峰", self.meta.parent, prepared_inputs=result)
        self.assertEqual("needs_information", science["status"])
        batch["representative_ions_confirmed"] = True
        manifest.write_text(json.dumps(batch))
        run, _ = analyze(manifest, "追踪未知峰", self.meta.parent)
        self.assertTrue(run["tracking"])
        first_line = tracking_report(run["tracking"], language="zh").splitlines()[0]
        self.assertIn("未搜索", first_line)
        self.assertIn("91, 95", first_line)
        self.assertIn("I/F1", first_line)

    def test_registered_ion_takes_precedence_and_respects_polarity(self):
        batch = {"targets": [{"nominal_mz": 91, "polarity": "-"}, {"nominal_mz": 92, "polarity": "+"}]}
        choice, _ = auto_functions(self.meta, self.profile, batch, {})
        self.assertEqual([91], choice[0]["masses"])
        custom = [{"function": 2, "detector": "UV", "wavelengths_nm": [260]}]
        self.assertEqual((custom, []), auto_functions(self.meta, self.profile, batch, {"functions": custom}))

    def test_candidate_ions_are_selected_with_reference_standards_in_the_batch(self):
        batch = {"_include_candidate_ions": True, "reference_targets": [{"target_id": "P"}],
                 "samples": [{"role": "standard"}],
                 "reactions": {"r": {"product": {"mz_negative": 91.05}}}}
        choice, _ = auto_functions(self.meta, self.profile, batch, {"reaction_id": "r"})
        self.assertEqual([91], choice[0]["masses"])
        self.assertEqual("UV", choice[1]["detector"])

    def test_unknown_instrument_or_centroid_skips_automatic_nominal_panel(self):
        self.doc["instrument"] = "QTOF"
        self.meta.write_text(json.dumps(self.doc))
        choice, _ = auto_functions(self.meta, self.profile, {}, {})
        self.assertEqual(["UV"], [item["detector"] for item in choice])
        self.doc["instrument"] = "SQD2"
        self.meta.write_text(json.dumps(self.doc))
        self.flags.write_text("function,scan,continuum\n1,1,1\n1,2,0\n1,3,1\n")
        choice, _ = auto_functions(self.meta, self.profile, {}, {})
        self.assertEqual(["UV"], [item["detector"] for item in choice])

    def test_numeric_trace_export_preserves_all_coordinates(self):
        self.doc["curves"] = [{"function": 1, "channel": c} for c in ["TIC", "92.02", 91]]
        self.meta.write_text(json.dumps(self.doc))
        choice, _ = auto_functions(self.meta, None, {}, {})
        self.assertEqual([91, 92.02], choice[0]["masses"])

    def test_explicit_vendor_channel_is_a_search_scope(self):
        from check_inputs import missing_search_scope
        row = {"data_file": "I01.raw"}
        self.assertTrue(missing_search_scope({}, row))
        self.assertFalse(missing_search_scope({"functions": [{"function": 1, "detector": "MS",
                                                              "channel_indices": [1, 2]}]}, row))
