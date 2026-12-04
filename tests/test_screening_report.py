from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from candidate_delivery import other_report_issues
from screening_report import screening_report


class ScreeningReportTests(unittest.TestCase):
    def test_unresolved_and_quantified_targets_retain_their_own_sample_scope(self):
        samples = [{"method_id": "LC", "reaction_id": r, "sample_id": i, "injection_id": i}
                   for r, i in [("A", "s1"), ("B", "s2")]]
        common = {"method_id": "LC", "ranking": [], "pairs": [], "rows": [],
                  "reference_status": {"product": "available", "internal_standard": "reference_not_registered"},
                  "registered_references": {"product": {"reference_injection_id": "ref", "uv_window_min": [.25, .35]}}}
        unresolved = dict(common, target_id="acid", reaction_ids=["A"], status="unresolved_reference")
        observed = dict(common, target_id="amine", status="screened", channel_id="UV", wavelength_nm=254,
                        reference_status={"product": "available", "internal_standard": "available"},
                        reference_observations={"product": "refP", "internal_standard": "refIS"},
                        ranking=[{"rank": 1, "injection_id": "s2", "response": 1.25}],
                        rows=[{"injection_id": "s2", "sample_id": "s|2", "product_status": "matched",
                               "internal_standard_status": "matched", "product_observation_id": "pk-P",
                               "internal_standard_observation_id": "pk-IS", "status": "screening_response", "response": 1.25}])
        run = {"samples": samples, "status": "partial", "target_screen": {
            "status": "evaluated", "targets": [unresolved, observed]}, "selection": {"status": "not_requested"}}
        for lang in ("en", "zh"):
            report = screening_report(run, lang)
            left, right = report.split("## LC · amine")
            self.assertIn("| s1 |", left)
            self.assertNotIn("| s2 |", left)
            self.assertIn("ref | [0.25, 0.35]", left)
            self.assertIn("pk-P", right)
            self.assertIn("pk-IS", right)
            self.assertIn("s\\|2", right)
            self.assertIn("| 1.25 | 1 |", right)
            self.assertNotIn("| s1 |", right)
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / "target_screen.md").write_text(report, encoding="utf-8")
                self.assertEqual(other_report_issues(folder, set()), [])

    def test_design_only_selection_lists_reason_limit_and_physical_location(self):
        run = {"status": "partial", "samples": [], "target_screen": {}, "selection": {
            "status": "selected", "basis": "condition_design_only", "requested_count": 1,
            "selected": [{"injection_id": "I5", "sample_id": "S5", "plate_id": "P", "well": "B2",
                          "reason": "condition_design_for_nmr_identification"}],
            "limitations": ["Condition-design selections support NMR identification; target amounts are unresolved."]}}
        for lang, limitation in (("en", "target amounts are unresolved"), ("zh", "目标含量仍待测定")):
            report = screening_report(run, lang)
            self.assertIn("| I5 | S5 | P/B2 |", report)
            self.assertIn(limitation, report)
            self.assertNotIn("screening_response", report)
