import csv
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from extract_features import extract, link


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_independent_detectors_ambiguous_links_and_partial_batch(self):
        specs = [("uv", "UV", "pda", 280, [20, 75]), ("m1", "MS", "ion", 150, [25, 50]),
                 ("m2", "MS", "ion", 152, [25])]
        with (self.root / "traces.csv").open("w", newline="") as stream:
            w = csv.writer(stream)
            w.writerow("channel_id,detector,timebase,wavelength_nm,mz,polarity,rt_min,intensity".split(","))
            for channel, detector, clock, value, positions in specs:
                for point in range(100):
                    signal = sum(max(0, 3 - abs(point - pos)) for pos in positions)
                    w.writerow([channel, detector, clock, value if detector == "UV" else "",
                                value if detector == "MS" else "", "+" if detector == "MS" else "",
                                point / 100, signal])
        samples = [{"injection_id": name, "method_id": "m", "data_file": file}
                   for name, file in [("ref", "traces.csv"), ("bad", "missing.csv")]]
        calibration = {"injection_id": "ref", "uv_channel_id": "uv", "ms_channel_id": "m1",
                       "uv_window_min": [.19, .21], "ms_window_min": [.24, .26], "tolerance_min": .02}
        d = extract({"format": "trace_csv", "samples": samples, "calibrations": [calibration]}, self.root)
        self.assertEqual([e["injection_id"] for e in d["failures"]], ["bad"])
        self.assertEqual(len(d["observations"]), 5)
        self.assertTrue(all("apex_point_index" in o and "apex_scan" not in o for o in d["observations"]))
        self.assertAlmostEqual(d["calibrations"][0]["delay_min"], .05)
        self.assertEqual([e["status"] for e in d["associations"]], ["ambiguous", "ambiguous"])
        self.assertEqual(len(d["coverage"]), 3)

    def test_json_curves_keep_scans_and_declared_mass_scope(self):
        doc = {"functions": [{"function": 1, "type": "Scan", "scans": 11}],
               "curves": [{"function": 1, "channel": "102", "times": [i*.01 for i in range(11)],
                           "signal": [0,0,0,0,1,3,1,0,0,0,0], "scans": list(range(2,24,2))}]}
        (self.root / "export.json").write_text(json.dumps(doc))
        fn = {"function": 1, "detector": "MS", "polarity": "+", "masses": [102], "intensity_unit": "counts"}
        s = {"injection_id": "i", "method_id": "m", "path": "export.json", "format": "dac"}
        d = extract({"samples": [s], "functions": [fn]}, self.root)
        self.assertEqual(d["observations"][0]["apex_scan"], 12)
        self.assertEqual(d["observations"][0]["intensity_unit"], "counts")
        self.assertEqual(d["coverage"][0]["intensity_unit"], "counts")
        fn["discover_nominal"] = [100, 102]
        failed = extract({"samples": [s], "functions": [fn]}, self.root)
        self.assertIn("full-scan binary", failed["failures"][0]["error"])
        self.assertFalse(failed["coverage"])

    def test_unlisted_mass_is_discovered_only_on_verified_profile(self):
        path = self.root / "all.bin"
        with path.open("wb") as stream:
            for i, intensity in enumerate([0,0,0,0,1,4,2,0,0,0,0]):
                stream.write(struct.pack("<iifi", 4, 5+i, i*.01, 5))
                stream.write(np.array([100,101,102,103,104,0,0,intensity,0,0], dtype="<f4").tobytes())
        doc = {"functions": [{"function": 4, "type": "Scan", "scans": 11}]}
        (self.root / "scans.json").write_text(json.dumps(doc))
        fn = {"function": 4, "detector": "MS", "polarity": "-", "discover_nominal": [100,104]}
        s = {"injection_id": "i", "method_id": "m", "path": "scans.json", "profile": "all.bin", "format": "dac"}
        plan = {"samples": [s], "functions": [fn]}
        self.assertTrue(extract(plan, self.root)["failures"])
        fn["representation"] = "profile"
        d = extract(plan, self.root)
        self.assertEqual(len(d["coverage"]), 5)
        self.assertEqual([(o["mz"], o["apex_scan"]) for o in d["observations"]], [(102, 10)])
        self.assertIsNone(d["observations"][0]["intensity_unit"])
        self.assertFalse(d["associations"])
        sidecar = self.root / "all.bin.csv"
        sidecar.write_text("function,scan,continuum\n" + "".join(f"4,{5+i},0\n" for i in range(11)))
        rejected = extract(plan, self.root)
        self.assertIn("centroid", rejected["failures"][0]["error"])
        self.assertFalse(rejected["observations"])

    def test_shallow_valley_preserves_region_area_flag(self):
        data = [0]*9 + [1, 4, 8, 7, 4, 6, 7, 5, 1] + [0]*9
        (self.root / "peaks.csv").write_text("channel_id,detector,wavelength_nm,rt_min,intensity\n"
            + "".join(f"UV,UV,250,{i/100},{x}\n" for i,x in enumerate(data)))
        s = {"injection_id": "sample", "method_id": "m", "path": "peaks.csv"}
        d = extract({"samples": [s], "format": "trace_csv"}, self.root)
        self.assertEqual(len(d["observations"]), 2)
        for ob in d["observations"]:
            self.assertEqual(ob["area_status"], "unresolved_region_area")
            self.assertIn("neighboring_peaks_unresolved", ob["area_flags"])

    def test_same_trace_source_and_copy_are_isolated(self):
        table = "channel_id,detector,wavelength_nm,rt_min,intensity,intensity_unit\n" + "".join(
            f"UV,UV,250,{i/100},{y},mAU\n" for i, y in enumerate([0,0,0,0,1,4,1,0,0,0,0]))
        (self.root / "a.csv").write_text(table)
        (self.root / "copy.csv").write_text(table)
        (self.root / "separate.csv").write_text(table.replace(",4,mAU", ",8,mAU"))
        (self.root / "inconsistent.csv").write_text(table.replace(",4,mAU", ",4,AU"))
        samples = [{"injection_id": str(i), "method_id": "m", "path": path} for i,path in
                   enumerate(["a.csv", "a.csv", "copy.csv", "separate.csv", "inconsistent.csv"])]
        d = extract({"format": "trace_csv", "samples": samples}, self.root)
        self.assertEqual([(f["injection_id"], f["status"]) for f in d["failures"]],
                         [("0","duplicate_export"), ("1","duplicate_export"), ("2","duplicate_export"),
                          ("4","read_or_processing_failed")])
        self.assertEqual(d["failures"][0]["also_used_by"], ["1", "2"])
        self.assertEqual([(o["injection_id"], o["intensity_unit"]) for o in d["observations"]], [("3", "mAU")])
        self.assertEqual(d["coverage"][0]["intensity_unit"], "mAU")

    def test_decimal_mass_and_partial_export_coverage(self):
        curves = [{"function": 1, "channel": name, "times": [0, .01, .02, .03, .04],
                   "signal": [0, 0, height, 0, 0]}
                  for name, height in (("123.4570", 4), ("123.456789", 100))]
        curves.append(dict(curves[0], channel="222", scans=[0, 1, 2.5, 3, 4]))
        doc = {"functions": [{"function": 1, "type": "Scan", "scans": 5}], "curves": curves}
        (self.root / "e.json").write_text(json.dumps(doc))
        plan = {"format": "dac", "samples": [{"injection_id": "i", "method_id": "m", "path": "e.json"}],
                "functions": [{"function": 1, "detector": "MS", "polarity": "+",
                               "masses": [123.457, 123.456789, 222, 333]}],
                "detection": {"MS": {"noise_multiplier": 0}}}
        result = extract(plan, self.root)
        self.assertFalse(result["failures"])
        self.assertEqual({o["channel_id"]: o["peak_intensity"] for o in result["observations"]},
                         {"F1:MS:123.457:+": 4, "F1:MS:123.456789:+": 100})
        self.assertEqual({c["channel_id"] for c in result["channel_failures"]}, {"F1:MS:222:+", "F1:MS:333:+"})

    def test_floating_window_includes_boundary_and_respects_low_intensity_units(self):
        header = "channel_id,detector,wavelength_nm,rt_min,intensity\n"
        times = [.2, .25, .3, .35, .4, .45, .5, .55]
        values = [0, 0, 0, 2e-21, 4e-21, 2e-21, 0, 0]
        (self.root / "p.csv").write_text(header + "".join(f"UV,UV,250,{t},{y}\n" for t,y in zip(times,values))
                                         + "bad,UV,250,0,NaN\n")
        plan = {"format": "trace_csv", "samples": [{"injection_id": "i", "method_id": "m", "path": "p.csv"}],
                "detection": {"UV": {"noise_multiplier": 0}}}
        result = extract(plan, self.root)
        self.assertFalse(result["failures"])
        self.assertEqual(result["channel_failures"][0]["channel_id"], "bad")
        peak, = result["observations"]
        self.assertEqual((peak["left_rt_min"], peak["right_rt_min"]), (.3,.5))
        self.assertAlmostEqual(peak["area"] / 4e-22, 1)

    def test_measured_delay_includes_exact_edge_only(self):
        def obs(inj, kind, name, time):
            return {"injection_id": inj, "method_id": "m", "detector": kind, "polarity": "+", "timebase": kind,
                    "channel_id": kind, "observation_id": name, "rt_min": time}
        peaks = [obs("ref", "UV", "u0", .1), obs("ref", "MS", "m0", .2),
                 obs("s", "UV", "u1", .2), obs("s", "MS", "boundary", .2), obs("s", "MS", "outside", .19999999)]
        plan = [{"injection_id": "ref", "uv_channel_id": "UV", "ms_channel_id": "MS",
                 "uv_window_min": [0,.15], "ms_window_min": [.18,.25], "tolerance_min": .1}]
        _, edges = link(peaks, plan)
        self.assertEqual([e["ms_observation_id"] for e in edges if e["uv_observation_id"] == "u1"], ["boundary"])

    def test_unsampled_mass_splits_trace_and_pda_alias_is_counted_once(self):
        with (self.root / "p.bin").open("wb") as stream:
            for i, y in enumerate([0, 0, 5, 0, 0, 0, 0, 0, 7, 0, 0]):
                axes = ([100,102], [0,0]) if i == 5 else ([100,101,102], [0,y,0])
                for fn, (x_axis, signal) in [(1, axes), (2, ([250,252,254], [0,y,0]))]:
                    stream.write(struct.pack("<iifi", fn, i+1, i*.01, len(x_axis)))
                    stream.write(np.array([*x_axis, *signal], dtype="<f4").tobytes())
        doc = {"functions": [{"function":1,"type":"Scan","scans":11}, {"function":2,"type":"Diode Array","scans":11}]}
        (self.root / "p.json").write_text(json.dumps(doc))
        plan = {"format":"dac","samples":[{"injection_id":"i","method_id":"m","path":"p.json","profile":"p.bin"}],
                "functions":[{"function":1,"detector":"MS","polarity":"+","representation":"profile","masses":[101,105]},
                             {"function":2,"detector":"UV","wavelengths_nm":[251.8,252,270]}],
                "detection":{"MS":{"noise_multiplier":0},"UV":{"noise_multiplier":0}}}
        result = extract(plan, self.root)
        self.assertFalse(result["failures"])
        ms = [o for o in result["observations"] if o["detector"] == "MS"]
        self.assertEqual([o["apex_scan"] for o in ms], [3,9])
        self.assertLess(ms[0]["right_scan"], 6)
        self.assertGreater(ms[1]["left_scan"], 6)
        gaps = {c["channel_id"]:c for c in result["channel_failures"]}
        self.assertEqual(gaps["F1:MS:101:+"]["status"], "channel_not_sampled")
        self.assertAlmostEqual(gaps["F1:MS:101:+"]["rt_min"], .05)
        self.assertIn("F1:MS:105:+", gaps)
        self.assertIn("F2:UV:270", gaps)
        uv = [o for o in result["observations"] if o["detector"] == "UV"]
        self.assertEqual(len(uv), 2)
        self.assertEqual(uv[0]["channel_id"], "F2:UV:252")
        self.assertEqual(uv[0]["channel_aliases"], ["F2:UV:251.8"])


if __name__ == "__main__":
    unittest.main()
