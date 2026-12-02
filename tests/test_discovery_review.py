import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from check_delivery import structure_report, tracking_report
from review_discovery import build_review, verify_review


def tracking_data():
    obs = [{"observation_id": o, "injection_id": i, "role": "reaction", "status": "detected",
            "group_id": "G1", "match_status": "matched", "area": area}
           for o, i, area in (("o1", "I1", 5.0), ("o2", "I2", 10.0))]
    group = {"group_id": "G1", "observation_ids": ["o1", "o2"], "method_id": "M",
             "channel_id": "UV1", "rt_min": 1.1}
    matrix = [{"group_id": "G1", "injection_id": row["injection_id"], "observation_id": row["observation_id"],
               "response": value, "response_basis": "raw_area", "status": "detected"}
              for row, value in zip(obs, (5.0, 10.0))]
    comparisons = [{"group_id": "G1", "variable": "base", "left_injection_id": "I1", "right_injection_id": "I2",
                    "left_value": "A", "right_value": "B", "left_observation_id": "o1", "right_observation_id": "o2",
                    "left_response": 5.0, "right_response": 10.0, "difference": 5.0, "ratio": 2, "direction": "increase",
                    "comparison_status": "provisional", "limitations": ["test_only"], "response_basis": "raw_area"}]
    return {"task": "feature_tracking", "schema_version": 1, "groups": [group], "observations": obs,
            "comparisons": comparisons, "matrix": matrix, "conditions": {"I1": {"base": "A"}, "I2": {"base": "B"}}}


def assessment_data():
    # 文档中的虚构示例和测试共用，避免两者发生漂移。
    source = (SCRIPTS.parent / "references" / "discovery-review.md").read_text(encoding="utf-8")
    return json.loads(source.split("```json\n", 1)[1].split("\n```", 1)[0])


def feedback_event():
    return {"event_id": "experiment1", "observation_id": "o2", "candidate_id": "C1",
            "outcome": "identified", "method": "isolated_nmr", "source": "test-only fraction and NMR",
            "finding": "Test-only diagnostic correlations, linked to o2 by reinjection."}


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tracking = tracking_data()
        self.assessment = assessment_data()
        self.feature = self.assessment["features"][0]

    def test_cli_report_and_verify_without_reporting_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            for name, data in (("tracking", self.tracking), ("assessment", self.assessment)):
                (cwd / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
            def run(script, *args):
                return subprocess.run([sys.executable, "-B", "-S", str(SCRIPTS / script), *args], cwd=cwd,
                                      capture_output=True, text=True, encoding="utf-8", errors="replace")
            result = run("review_discovery.py", "tracking.json", "assessment.json", "-o", "review.json")
            self.assertEqual(result.returncode, 0, result.stderr)
            for task, payload, extra in (("feature_tracking", "tracking.json", []),
                                         ("structure_hypothesis", "review.json", ["--tracking", "tracking.json"])):
                cmd = [payload, "--task", task, *extra]
                report = task + ".md"
                result = run("check_delivery.py", *cmd, "--write-report", report)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(run("check_delivery.py", *cmd, "--report", report).returncode, 0)
                (cwd / report).write_text("edited", encoding="utf-8")
                self.assertNotEqual(run("check_delivery.py", *cmd, "--report", report).returncode, 0)
            self.assertNotEqual(run("review_discovery.py", "tracking.json", "assessment.json", "-o", "review.json").returncode, 0)

    def test_isolation_decisions_and_novelty(self):
        def action():
            return build_review(self.tracking, self.assessment)["revisions"][-1]["queue"][0]["action"]
        self.assertEqual(action(), "collect_evidence")
        self.feature.update(material="available", background="checked")
        self.assertEqual(action(), "prioritize_isolation")
        self.feature.update(expected_novelty="high")
        with self.assertRaises((KeyError, ValueError)):
            action()
        self.feature.update(novelty_reason="Test scope and closest precedent")
        self.assessment["feedback"] = [dict(feedback_event(), outcome="rejected")]
        self.assertEqual(action(), "collect_evidence")
        self.assessment["feedback"] = []
        self.feature["candidates"] = []
        self.assertEqual(action(), "collect_evidence")
        self.feature["material"] = "insufficient"
        self.assertEqual(action(), "defer")

    def test_conflicting_identified_alternatives_and_unresolved_peak(self):
        self.feature.update(material="available", background="checked")
        self.tracking["observations"][1]["area_status"] = "unresolved_region_area"
        result = build_review(self.tracking, self.assessment)
        self.assertEqual(result["revisions"][-1]["queue"][0]["action"], "collect_evidence")
        alternative = dict(self.feature["candidates"][0], candidate_id="C2", structure_or_class="different isomer")
        self.feature["candidates"].append(alternative)
        self.assessment["feedback"] = [feedback_event(), dict(feedback_event(), event_id="ic2", candidate_id="C2")]
        with self.assertRaisesRegex(ValueError, "conflicting identifications"):
            build_review(self.tracking, self.assessment)
        self.assessment["feedback"].append(dict(feedback_event(), event_id="correction", outcome="rejected"))
        current = build_review(self.tracking, self.assessment)["revisions"][-1]
        self.assertEqual(current["queue"][0]["candidates"][0]["candidate_id"], "C2")

    def test_reporting_checks_response_and_actual_condition_pair(self):
        for edit in ({"variable": "solvent"}, {"left_value": "DMSO"}, {"response_basis": "calibrated_yield"}):
            altered = copy.deepcopy(self.tracking)
            altered["comparisons"][0].update(edit)
            with self.assertRaises(ValueError):
                tracking_report(altered)
        self.tracking["observations"][1]["area"] = 999
        with self.assertRaisesRegex(ValueError, "integrated area"):
            tracking_report(self.tracking)

    def test_reused_peak_id_from_another_acquisition(self):
        self.tracking["inputs"] = [{"injection_id": "I2", "sha256": "a" * 64}]
        self.assessment["feedback"] = [feedback_event()]
        review = build_review(self.tracking, self.assessment)
        self.tracking["inputs"][0]["sha256"] = "b" * 64
        self.assessment["feedback"] = []
        with self.assertRaisesRegex(ValueError, "source or peak identity changed"):
            build_review(self.tracking, self.assessment, review)

    def test_scope_reassignment_and_tamper_detection(self):
        initial = build_review(self.tracking, self.assessment)
        revised = copy.deepcopy(self.assessment)
        revised["feedback"] = [dict(feedback_event(), assignments={"o2": "G2"})]
        pending = build_review(self.tracking, revised, initial)
        self.assertEqual(pending["revisions"][0], initial["revisions"][0])
        self.assertEqual(verify_review(pending, self.tracking)["withhold_comparison_groups"], ["G1", "G2"])
        self.assertIn("重新归组", structure_report(pending, self.tracking))
        blocked_trends = tracking_report(self.tracking, pending["revisions"][-1]["withhold_comparison_groups"])
        self.assertIn("暂停条件比较", blocked_trends)
        self.assertNotIn("increase", blocked_trends)
        corrected = copy.deepcopy(self.tracking)
        corrected["groups"][0]["observation_ids"] = ["o1"]
        corrected["groups"].append(dict(corrected["groups"][0], group_id="G2", observation_ids=["o2"]))
        corrected["observations"][1]["group_id"] = "G2"
        self.feature.update(group_id="G2")
        final = build_review(corrected, self.assessment, pending)
        self.assertEqual(verify_review(final, corrected)["queue"][0]["action"], "identified_in_selected_sample")
        self.assertEqual(final["revisions"][-1]["pending_assignments"], {})
        with self.assertRaises(ValueError):
            verify_review(final, self.tracking)
        final["revisions"][0]["assessment"]["reason"] = "modified"
        with self.assertRaises(ValueError):
            verify_review(final, corrected)

    def test_mass_match_cannot_confirm_or_transfer_identity(self):
        self.assessment["feedback"] = [dict(feedback_event(), method="ms1")]
        with self.assertRaises(ValueError):
            build_review(self.tracking, self.assessment)
        self.assessment["feedback"][0].update(method="single_crystal_xrd")
        self.feature.update(selected_observation_id="o1")
        rec = build_review(self.tracking, self.assessment)["revisions"][-1]["queue"][0]
        self.assertEqual(rec["candidates"][0]["status_in_selected_sample"], "hypothesis")
        self.assertNotEqual(rec["action"], "identified_in_selected_sample")

    def test_matrix_and_trend_checks(self):
        self.assertIn("test_only", tracking_report(self.tracking))
        self.tracking["comparisons"][0]["direction"] = "decrease"
        with self.assertRaises(ValueError):
            tracking_report(self.tracking)
        self.tracking["comparisons"] = []
        self.tracking["matrix"].pop()
        with self.assertRaises(ValueError):
            tracking_report(self.tracking)


if __name__ == "__main__":
    unittest.main()
