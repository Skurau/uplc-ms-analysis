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
        choice, limitations = auto_functions(self.meta, self.profile, {}, {})
        self.assertEqual([92, 93, 94], choice[0]["masses"])
        self.assertEqual("-", choice[0]["polarity"])
        self.assertEqual([254], choice[1]["wavelengths_nm"])
        self.assertTrue(any("representative nominal" in note for note in limitations))

    def test_registered_ion_takes_precedence_and_respects_polarity(self):
        batch = {"targets": [{"nominal_mz": 91, "polarity": "-"}, {"nominal_mz": 92, "polarity": "+"}]}
        choice, _ = auto_functions(self.meta, self.profile, batch, {})
        self.assertEqual([91], choice[0]["masses"])
        custom = [{"function": 2, "detector": "UV", "wavelengths_nm": [260]}]
        self.assertEqual((custom, []), auto_functions(self.meta, self.profile, batch, {"functions": custom}))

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
