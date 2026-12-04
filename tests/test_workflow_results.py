from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_delivery import tracking_report
from workflow_results import candidate_sampling_issues, compare_results, qualification_issues, target_response_issues


class WorkflowResultsTests(unittest.TestCase):
    def test_differences_include_the_processing_stage_and_both_values(self):
        record = {
            "samples": [{"injection_id": "I", "sample_id": "S"}],
            "coverage": [{"channel_id": "UV", "injection_id": "I", "scan_count": 10}],
            "observations": [{"observation_id": "I|UV|3", "injection_id": "I", "channel_id": "UV",
                              "apex_scan": 3, "left_scan": 1, "area": 1.5}],
            "tracking": {"matrix": [{"group_id": "G", "injection_id": "I", "response": 0.75}]},
            "selection": {"selected": [{"injection_id": "I", "reason": "response_range"}]},
            "future_task": {"unrecognized": [1]},
        }
        for stage, path, val in [
            ("samples", ("samples", 0, "sample_id"), "S2"),
            ("channels", ("coverage", 0, "scan_count"), 20),
            ("peak_selection", ("observations", 0, "apex_scan"), 4),
            ("integration_boundaries", ("observations", 0, "left_scan"), 2),
            ("areas", ("observations", 0, "area"), 1.499999999999),
            ("normalization", ("tracking", "matrix", 0, "response"), 0.5),
            ("ranking_selection", ("selection", "selected", 0, "reason"), "different"),
            ("task_results", ("future_task", "unrecognized", 0), 1.0),
        ]:
            with self.subTest(stage=stage):
                other = deepcopy(record)
                row = other
                for key in path[:-1]:
                    row = row[key]
                old = row[path[-1]]
                row[path[-1]] = val
                actual, difference = compare_results(record, other)
                self.assertEqual(stage, actual)
                self.assertIn(str(path[0]), difference["path"])
                self.assertEqual(old, difference["reference"])
                self.assertEqual(val, difference["comparison"])
                if path[0] == "observations":
                    self.assertEqual("I|UV|3", difference["context"]["observation_id"])
        self.assertEqual(compare_results(record, deepcopy(record)), (None, None))
        other = deepcopy(record)
        other["observations"][0].update(left_scan=2, area=7., apex_scan=5)
        self.assertEqual(compare_results(record, other)[0], "peak_selection")
        self.assertIsNotNone(compare_results({"x": None}, {})[0])
        self.assertIsNotNone(compare_results({"x": -0.0}, {"x": 0.0})[0])
        for field, old, new, stage in (("left_observation_id", "I|UV|3", "I|UV|5", "peak_selection"),
                                      ("right_baseline", 1.0, 2.0, "integration_boundaries"),
                                      ("area_flags", ["edge"], ["overlap"], "areas")):
            self.assertEqual(compare_results({"observations": [{field: old}]},
                                             {"observations": [{field: new}]})[0], stage)

    def test_candidate_requires_scoreable_registered_channels_for_every_target_and_injection(self):
        samples = {"I1": {}, "I2": {}}
        coverage = [{"injection_id": i, "status": "acquired", "detector": "MS", "channel_id": "201", "polarity": "+"}
                    for i in samples]
        candidate = {"samples": [{"injection_id": i, "status": "single_polarity_no_peak",
                       "target_statuses": {"P": "single_polarity_no_peak"},
                       "sampling_evidence": {"P": {"positive": {"status": "acquired", "channel_ids": ["201"]},
                                                   "negative": {"status": "ion_not_registered", "channel_ids": []}}}}
                    for i in samples]}
        self.assertEqual(candidate_sampling_issues(candidate, {"coverage": coverage}, samples), [])
        coverage[-1]["channel_id"] = "unrelated"
        for state in ("acquired", "insufficient_target_sampling", "target_not_sampled"):
            candidate["samples"][1]["sampling_evidence"]["P"]["positive"]["status"] = state
            self.assertTrue(any("I2/P/positive" in s for s in candidate_sampling_issues(candidate, {"coverage": coverage}, samples)))

    def test_known_target_accepts_covered_nondetection_and_rejects_unresolved_reactions(self):
        from screen_targets import screen
        rows = [{"sample_id": i, "injection_id": i, "method_id": "LC", "reaction_id": "r"} for i in ("stdP", "stdIS", "A", "B")]
        for row, component in zip(rows, ("product", "internal_standard")):
            row.update(role="standard", reference_for=[{"target_id": "P", "component": component}])
        samples = {r["injection_id"]: r for r in rows}
        common = {"detector": "UV", "wavelength_nm": 254, "channel_id": "UV", "timebase": "PDA"}
        coverage = [{**common, "injection_id": i, "status": "acquired", "rt_min": 0., "rt_max": 2.} for i in samples]
        peaks = [{**common, "injection_id": i, "method_id": "LC", "observation_id": f"{i}-{rt}", "rt_min": rt,
                  "left_rt_min": rt - .02, "right_rt_min": rt + .02, "area_status": "provisional_region_area",
                  "area_flags": [], "area": 2., "prominence": 1., "status": "detected"}
                 for i, rt in (("stdP", .5), ("stdIS", 1.), ("A", .5), ("A", 1.), ("B", 1.))]
        data = {"observations": peaks, "coverage": coverage}
        def assess():
            data["target_screen"] = screen(data, {"samples": rows})
            return target_response_issues(data, samples)
        self.assertEqual(assess(), [])
        coverage[-1]["rt_min"] = .8
        self.assertTrue(any("B/P" in issue for issue in assess()))
        coverage[-1]["rt_min"] = 0.
        peaks[-1]["area_flags"] = ["neighboring_peaks_unresolved"]
        self.assertTrue(any("B/P" in issue for issue in assess()))

    def test_qualification_requires_full_raw_coverage_and_the_recorded_report(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            digest = "a" * 64
            receipt = {"raw_sources": {"I": digest}, "prompt": "track unknown peaks", "language": "en"}
            tracking = {"schema_version": 1, "task": "feature_tracking", "conditions": {"I": {}},
                        "observations": [], "groups": [], "matrix": [], "comparisons": []}
            data = {"status": "complete", "task": ["feature_tracking"], "samples": [{"injection_id": "I"}],
                    "inputs": [{"injection_id": "I", "source_sha256": digest}],
                    "observations": [], "failures": [], "coverage": [{"injection_id": "I", "channel_id": "UV",
                        "status": "acquired"}], "tracking": tracking, "selection": {"status": "not_requested"}}
            path = root / "tracking_report.md"
            path.write_text(tracking_report(tracking), encoding="utf-8")
            self.assertEqual(qualification_issues(root, data, receipt), [])
            for key, value in (("task", ["structure_hypothesis"]), ("status", "partial"), ("coverage", [])):
                with self.subTest(key=key):
                    self.assertTrue(qualification_issues(root, {**data, key: value}, receipt))
            self.assertTrue(qualification_issues(root, data, {**receipt, "raw_sources": {}}))
            self.assertTrue(qualification_issues(root, data, {**receipt, "prompt": "select 2 samples for NMR"}))
            path.write_text("changed interpretation", encoding="utf-8")
            self.assertTrue(any("tracking_report.md" in i for i in qualification_issues(root, data, receipt)))
