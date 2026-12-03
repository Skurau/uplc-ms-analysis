import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from track_features import track


def sample(i, base="A", substrate="S", **fields):
    return {"sample_id": i, "injection_id": i, "method_id": "M",
            "conditions": {"base": base, "substrate_id": substrate}, **fields}


def ms(i, name="p", rt=1.0, area=10, **fields):
    return {"observation_id": i + name, "injection_id": i, "method_id": "M",
            "channel_id": "F1:MS:161:+", "detector": "MS", "rt_min": rt,
            "status": "detected", "polarity": "+", "mz": 161, "area": area,
            "intensity_unit": "counts", **fields}


class TrackingTests(unittest.TestCase):
    def test_area_comparison_qualifications_and_roles(self):
        samples = [sample("a"), sample("b", base="B"), sample("c", role="blank")]
        peaks = {"observations": [ms("a"), ms("b", area=30), ms("c")]}
        result = track({"samples": samples}, peaks)
        self.assertEqual(len(result["comparisons"]), 1)
        comparison = result["comparisons"][0]
        self.assertEqual(comparison["ratio"], 3)
        self.assertEqual(comparison["comparison_status"], "provisional")
        self.assertEqual(set(comparison["limitations"]), {
            "signal_observed_in_blank", "sample_preparation_comparability_unverified"})
        samples[0]["dilution_factor"] = 10
        self.assertFalse(track({"samples": samples}, peaks)["comparisons"])

    def test_targeted_channels_and_orthogonal_evidence(self):
        samples = [sample("a"), sample("b", substrate="T")]
        peaks = {"observations": [ms("a"), ms("b")]}
        self.assertEqual(len(track({"samples": samples}, peaks)["groups"]), 2)
        for i in ("a", "b"):
            peaks["observations"].append(ms(
                i, name="u", detector="UV", channel_id="F3:UV:280", mz=None,
                wavelength_nm=280, uv_spectrum={"wavelength_nm": [240, 260, 280],
                                               "intensity": [3, 5, 1]}))
            peaks.setdefault("associations", []).append({
                "uv_observation_id": i + "u", "ms_observation_id": i + "p",
                "status": "time_compatible"})
        result = track({"samples": samples}, peaks)
        self.assertEqual(len(result["groups"]), 2)
        self.assertEqual(len(result["comparisons"]), 2)
        self.assertTrue(all(c["variable"] == "substrate_id" for c in result["comparisons"]))
        peaks["associations"][1]["status"] = "ambiguous"
        self.assertEqual(len(track({"samples": samples}, peaks)["groups"]), 4)

    def test_competing_peaks_and_feedback_split(self):
        batch = {"samples": [sample("a"), sample("b", base="B")]}
        peaks = {"observations": [ms("a"), ms("b"), ms("b", name="neighbor", rt=1.01)]}
        original = track(batch, peaks)
        self.assertEqual(len(original["match_edges"]), 2)
        self.assertEqual({o["match_status"] for o in original["observations"]}, {"ambiguous"})
        self.assertFalse(original["comparisons"])
        updated = track(batch, peaks, {"reason": "standard and reinjection record A",
                        "assignments": {"ap": "U1", "bp": "U1", "bneighbor": "U2"}})
        self.assertEqual(len(updated["comparisons"]), 1)
        self.assertEqual(updated["comparisons"][0]["group_id"], "U1")
        with self.assertRaises(ValueError):
            track(batch, peaks, {"reason": "bad", "assignments": dict.fromkeys(
                ("ap", "bp", "bneighbor"), "U1")})

    def test_missing_coverage_and_unquantifiable_area(self):
        samples = [sample(i) for i in "abcde"]
        peaks = {"observations": [ms("a", area_status="unquantifiable")],
                 "coverage": [{"injection_id": "b", "method_id": "M", "channel_id": "F1:MS:161:+",
                               "rt_min": 0.2, "rt_max": 1.8, "status": "acquired"}],
                 "failures": [{"injection_id": "e", "status": "read_or_processing_failed"}]}
        samples[3]["method_id"] = "M2"
        result = track({"samples": samples}, peaks)
        self.assertEqual([r["status"] for r in result["matrix"]],
                         ["detected", "no_matched_peak", "coverage_unknown", "different_method",
                          "read_or_processing_failed"])
        self.assertTrue(all(r["response"] is None for r in result["matrix"]))

    def test_units_and_unresolved_regions(self):
        batch = {"samples": [sample("a", comparison_set="M"), sample("b", base="B", comparison_set="M")]}
        peaks = {"observations": [ms("a"), ms("b", intensity_unit="counts/s")]}
        self.assertFalse(track(batch, peaks)["comparisons"])
        peaks["observations"][1].pop("intensity_unit")
        self.assertIn("intensity_unit_unverified", track(batch, peaks)["comparisons"][0]["limitations"])
        peaks["observations"][1]["area_status"] = "unresolved_region_area"
        self.assertFalse(track(batch, peaks)["comparisons"])
        self.assertIsNone(track(batch, peaks)["matrix"][1]["response"])

    def test_change_in_reagent_prevents_single_base_claim(self):
        batch = {"samples": [sample("a", reaction_id="RA"), sample("b", base="B", reaction_id="RB")],
                 "reactions": {"RA": {"reagents": ["r"]}, "RB": {"reagents": ["s"]}}}
        peaks = {"observations": [ms("a"), ms("b", area=30)]}
        self.assertFalse(track(batch, peaks)["comparisons"])
        batch["reactions"]["RB"]["reagents"] = ["r"]
        self.assertEqual(track(batch, peaks)["comparisons"][0]["variable"], "base")
        for s in batch["samples"]:
            s.pop("reaction_id")
            del s["conditions"]["substrate_id"]
        result = track(batch, peaks)
        self.assertEqual(len(result["groups"]), 2)
        self.assertFalse(result["comparisons"])
        for s in batch["samples"]:
            s["conditions"]["substrate"] = "S"
        self.assertEqual(track(batch, peaks)["comparisons"][0]["variable"], "base")

    def test_normalization_across_functions_requires_shared_validation(self):
        batch = {"samples": [sample("a"), sample("b", base="B")]}
        peaks = {"observations": []}
        for s in batch["samples"]:
            i = s["sample_id"]
            peaks["observations"].extend([ms(i, timebase="F1:MS"), ms(i, name="IS", rt=1.5, area=5, mz=240,
                                          channel_id="F2:MS:240:+", timebase="F2:MS")])
            s["normalizers"] = {"F1:MS:161:+": {"observation_id": i+"IS", "standard_id":"IS", "addition_id":"batch"}}
        result = track(batch, peaks)
        self.assertEqual(sum(r["response_basis"] == "incompatible_standard_function" for r in result["matrix"]), 2)
        self.assertFalse(any(c["response_basis"] == "internal_standard_ratio" for c in result["comparisons"]))
        for s in batch["samples"]:
            s["normalizers"]["F1:MS:161:+"]["cross_function_validation_id"] = "paired-response-validation"
        result = track(batch, peaks)
        self.assertEqual(sum(c["response_basis"] == "internal_standard_ratio" for c in result["comparisons"]), 1)

    def test_failed_channel_cannot_report_acquired_absence(self):
        batch = {"samples": [sample("a"), sample("b")]}
        failure = {"injection_id":"b", "method_id":"M", "channel_id":"F1:MS:161:+",
                   "status":"channel_processing_failed", "error":"bad axis"}
        peaks = {"observations":[ms("a")], "channel_failures":[failure], "coverage":[failure]}
        result = track(batch, peaks)
        self.assertEqual(result["matrix"][1]["status"], "channel_processing_failed")
        self.assertEqual(result["channel_failures"], [failure])

    def test_failed_segments_only_affect_their_time_ranges(self):
        batch = {"samples": [sample("a"), sample("b")]}
        channel = {"injection_id": "b", "method_id": "M", "channel_id": "F1:MS:161:+"}
        success = {**channel, "trace_segment": 11, "rt_min": .8, "rt_max": 1.2, "status": "acquired"}
        early = {**channel, "trace_segment": 1, "rt_min": .4, "rt_max": .7, "status": "channel_not_sampled"}
        late = {**channel, "trace_segment": 25, "rt_min": 1.4, "rt_max": 1.5, "status": "insufficient_points"}
        peaks = {"observations": [ms("a", rt=.6), ms("a", "late", rt=1.45), ms("a", "covered", rt=1.15),
                                  ms("a", "outside", rt=2.0), ms("b", rt=1.05, trace_segment=11)],
                 "coverage": [success, early, late], "channel_failures": [early, late]}
        result = track(batch, peaks)
        statuses = {r["status"] for r in result["matrix"] if r["injection_id"] == "b"}
        self.assertEqual(statuses, {"detected", "channel_not_sampled", "insufficient_points",
                                    "no_matched_peak", "outside_reported_coverage"})
        without_failure_list = {**peaks, "channel_failures": []}
        self.assertEqual(track(batch, without_failure_list)["matrix"], result["matrix"])
        peaks["observations"][-1].update(left_rt_min=.65, right_rt_min=1.1)
        with self.assertRaisesRegex(ValueError, "overlaps a failed acquisition"):
            track(batch, peaks)

    def test_segment_without_bounds_and_whole_channel_failure(self):
        batch = {"samples": [sample("a"), sample("b")]}
        channel = {"injection_id": "b", "method_id": "M", "channel_id": "F1:MS:161:+"}
        failure = {**channel, "trace_segment": 2, "status": "channel_processing_failed"}
        peaks = {"observations": [ms("a", rt=.7), ms("b", trace_segment=3)],
                 "coverage": [{**channel, "trace_segment": 3, "rt_min": .6, "rt_max": 1.1, "status": "acquired"}],
                 "channel_failures": [failure]}
        result = track(batch, peaks)
        self.assertIn("no_matched_peak", [r["status"] for r in result["matrix"]])
        failure.pop("trace_segment")
        with self.assertRaisesRegex(ValueError, "overlaps a failed acquisition"):
            track(batch, peaks)

    def test_measured_shift_and_internal_standard(self):
        samples = [sample("a", comparison_set="equal"), sample("b", base="B", comparison_set="equal",
                   rt_alignment={"source": "anchor", "offset_min": 0.09})]
        peaks = {"observations": []}
        for i, shift, area in (("a", 0, 10), ("b", .09, 30)):
            peaks["observations"].extend([ms(i, rt=1 + shift, area=area),
                                          ms(i, name="IS", rt=1.8 + shift, area=5,
                                             channel_id="F1:MS:240:+", mz=240)])
            next(s for s in samples if s["sample_id"] == i)["normalizers"] = {
                "F1:MS:161:+": {"observation_id": i + "IS", "standard_id": "Std", "addition_id": "A"}}
        result = track({"samples": samples}, peaks)
        norm = next(c for c in result["comparisons"] if c["response_basis"] == "internal_standard_ratio")
        self.assertEqual((norm["left_response"], norm["right_response"]), (2, 6))
        self.assertEqual(norm["comparison_status"], "comparable_response")
        self.assertEqual(result["rt_alignments"]["b"]["source"], "anchor")
        peaks["observations"][-1]["intensity_unit"] = "counts/s"
        result = track({"samples": samples}, peaks)
        self.assertFalse(any(c["response_basis"] == "internal_standard_ratio" for c in result["comparisons"]))


if __name__ == "__main__":
    unittest.main()
