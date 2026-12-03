from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from first_analysis import request_text, resolve_tasks, unmet_outputs


class FirstIntentTests(unittest.TestCase):
    def test_explicit_exclusions_and_task_defaults(self):
        cases = [
            ("只追踪副产物，不做结构推断。", ["feature_tracking"]),
            ("Only track unknown peaks, do not infer structures or report yields.", ["feature_tracking"]),
            ("不要定量分析，只追踪未知峰", ["feature_tracking"]),
            ("比较已知产物的条件筛选，不做副产物追踪。", ["known_target"]),
            ("Please analyze unknown targets", ["feature_tracking"]),
            ("原计划比较已知产物，这次只追踪未知峰", ["feature_tracking"]),
            ("比较已知产物，同时追踪副产物并推测其结构", ["known_target", "feature_tracking", "structure_hypothesis"]),
        ]
        for query, expected in cases:
            with self.subTest(query=query):
                self.assertEqual(expected, resolve_tasks(query, {"task": "known_target"}))
        self.assertEqual(["known_target"], resolve_tasks("处理这批样品", {"task": "known_target"}))
        self.assertEqual([], resolve_tasks("不要定量分析", {"task": "known_target"}))

    def test_screening_only_cannot_fulfill_yield_request(self):
        result = {"coverage": [{"status": "acquired"}], "tracking": {}, "target_screen": {}}
        prepared = [{"method_id": "lc"}]
        self.assertTrue(unmet_outputs("calculate product yield", result, prepared))
        self.assertFalse(unmet_outputs(request_text("筛选目标，不报告收率")[0], result, prepared))

    def test_original_request_is_response_comparison_plus_future_nmr(self):
        prompt = "解析一下“<输入目录>”，比较不同条件下两类产物的相对响应，再推荐 10 管有代表性的样品做核磁定量，结果放在“<输出目录>”。用中文交付"
        self.assertEqual(["feature_tracking"], resolve_tasks(prompt, {}))
        result = {"coverage": [{"status": "acquired"}], "tracking": {}, "target_screen": {}}
        missing = unmet_outputs(request_text(prompt)[0], result, [{"method_id": "lc"}])
        self.assertEqual(1, len(missing))
        self.assertIn("comparison", missing[0])
        result["tracking"]["comparisons"] = [{"group_id": "feature1"}]
        self.assertEqual([], unmet_outputs(request_text(prompt)[0], result, [{"method_id": "lc"}]))

    def test_missing_coverage_or_unverified_acquisition_method(self):
        result = {"coverage": [], "tracking": {}, "target_screen": {}}
        missing = unmet_outputs("追踪副产物", result, [{"method_id": "unverified:s1"}])
        self.assertEqual(2, len(missing))
