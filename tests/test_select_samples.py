from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from select_samples import select_samples, selection_count


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.batch = {"samples": [
            {"sample_id": k, "injection_id": k, "method_id": "m", "conditions": {"a": a, "b": b}}
            for k, a, b in [("a", 0, 0), ("b", 0, 1), ("c", 1, 0), ("d", 1, 1)]]}
        self.screen = {"targets": [{"target_id": "p", "method_id": "m", "status": "screened",
                                    "rows": [{"injection_id": k, "status": "screening_response", "response": v}
                                             for k, v in [("a", 9), ("b", 1), ("c", 8)]],
                                    "pairs": [{"left_injection_id": "a", "right_injection_id": k, "factor": factor}
                                              for k, factor in [("b", "b"), ("c", "a")]]}]}

    def test_request_scope_and_quantity(self):
        self.assertEqual(selection_count("比较不同条件下两类产物的相对响应，再推荐 10 管有代表性的样品做核磁定量"),
                         ("requested", 10))
        self.assertEqual(selection_count("比较不同条件再推荐十二管做核磁"), ("requested", 12))
        self.assertEqual(selection_count("推荐一百零二份样品做核磁"), ("requested", 102))
        for text in ["不要推荐10管做核磁", "暂不选样，用核磁", "测核磁的候选有10管",
                     "Do not select 10 representative samples for NMR"]:
            self.assertEqual(selection_count(text)[0], "not_requested")
        for text in ["推荐五到十管做核磁", "推荐有代表性的核磁样品"]:
            self.assertEqual(selection_count(text)[0], "needs_count")

    def test_reproducible_matched_pairs_and_design_labels(self):
        result = select_samples("推荐四管做核磁", self.batch, self.screen)
        self.assertEqual(result["status"], "selected")
        self.assertEqual([r["injection_id"] for r in result["selected"]], ["a", "b", "c", "d"])
        self.assertEqual(result["selected"][0]["partner_injection_id"], "b")
        self.assertEqual(result["selected"][-1]["reason"], "condition_design_for_nmr_identification")
        self.batch["samples"].reverse()
        for field in ("pairs", "rows"):
            self.screen["targets"][0][field].reverse()
        self.assertEqual(select_samples("推荐四管做核磁", self.batch, self.screen), result)

    def test_condition_only_deduplicates_tubes_and_excludes_standards(self):
        a = self.batch["samples"][0]
        a.update(plate_id="P", well="A1")
        self.batch["samples"].append({**deepcopy(a), "injection_id": "repeat", "conditions": {"a": 3}})
        self.batch["samples"].append({"sample_id": "ref", "injection_id": "ref", "role": "standard"})
        result = select_samples("挑五管做核磁", self.batch, {})
        self.assertEqual(result["status"], "insufficient_samples")
        self.assertEqual(result["basis"], "condition_design_only")
        self.assertEqual([r["injection_id"] for r in result["selected"]], ["a", "d", "b", "c"])
        self.assertTrue(result["limitations"])
        for s in self.batch["samples"]:
            s.pop("conditions", None)
        self.assertFalse(select_samples("挑五管做核磁", self.batch, {})["selected"])


if __name__ == "__main__":
    unittest.main()
