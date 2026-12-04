import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evaluate_candidate_labels import score_windows


class WindowEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.positive = {"label_id": "L1", "injection_id": "s", "target_id": "T", "reference": "independent fixture",
                         "context": "reaction", "endpoint": "paired_candidate", "expected": "present",
                         "channels": {"+": "p", "-": "n"}, "rt_window_min": [.99, 1.02]}
        self.labels = {"schema": "candidate-window-labels-v1", "study_id": "synthetic", "labels": [self.positive]}
        self.science = {"samples": [{"injection_id": "s", "role": "reaction"}, {"injection_id": "b", "role": "blank"}],
                        "observations": [], "coverage": [], "candidate_comparison": {
                            "protocol": "dual-polarity-candidates-v2", "samples": [{
                                "injection_id": "s", "target_statuses": {"T": "paired_candidate"},
                                "sampling_evidence": {"T": {"positive": {"channel_ids": ["p"]}, "negative": {"channel_ids": ["n"]}}},
                                "ambiguous_observation_ids": []}],
                            "groups": [{"candidate_target_ids": ["T"], "target_id": "T", "method_id": "m", "reaction_id": "r",
                                        "members": [{"injection_id": "s", "positive_observation_id": "s+", "negative_observation_id": "s-"}]}],
                            "single_polarity_groups": []}}
        for i in ("s", "b"):
            for sign, ch in (("+", "p"), ("-", "n")):
                common = {"injection_id": i, "detector": "MS", "channel_id": ch, "polarity": sign}
                self.science["coverage"].append({**common, "rt_min": .5, "rt_max": 2, "status": "acquired"})
                if i == "s":
                    self.science["observations"].append({**common, "observation_id": i + sign, "rt_min": 1, "status": "detected"})

    def outcome(self):
        return score_windows(self.science, self.labels)["windows"][0]["outcome"]

    def test_multiple_truth_controls(self):
        self.science["candidate_comparison"]["protocol"] = "dual-polarity-candidates-v3"
        self.labels["labels"].extend([
            {**self.positive, "label_id": "L2", "rt_window_min": [1.3, 1.4]},
            {**self.positive, "label_id": "L3", "injection_id": "b", "context": "blank", "endpoint": "ion_peak",
             "channels": {"+": "p"}, "expected": "absent"}])
        self.assertEqual(score_windows(self.science, self.labels)["counts"],
                         {"true_positive": 1, "false_negative": 1, "true_negative": 1})
        self.positive.update(context="neighbor", expected="absent")
        result = score_windows(self.science, self.labels)
        self.assertEqual(result["counts"]["false_positive"], 1)
        self.assertEqual(result["wrong_neighbor_assignments"], 1)

    def test_unknown_ambiguous_and_gap_are_not_negatives(self):
        self.positive["expected"] = "unknown"
        self.assertEqual(self.outcome(), "truth_unknown")
        self.positive["expected"] = "absent"
        self.science["candidate_comparison"]["samples"][0]["ambiguous_observation_ids"] = ["s+"]
        self.assertEqual(self.outcome(), "ambiguous")
        self.science["coverage"][0]["rt_min"] = 1
        self.assertEqual(self.outcome(), "insufficient_coverage")

    def test_window_edge_and_unregistered_channel(self):
        self.science["observations"][1]["rt_min"] = 1.021
        self.assertEqual(self.outcome(), "ambiguous")
        self.positive["channels"]["+"] = "other"
        self.science["coverage"].append({**self.science["coverage"][0], "channel_id": "other"})
        self.assertEqual(self.outcome(), "target_not_evaluable")

    def test_single_lead_excludes_a_paired_partner(self):
        self.positive.update(endpoint="single_polarity_lead", channels={"+": "p"})
        m = {"injection_id": "s", "observation_id": "s+", "counterpart_by_target": {"T": "paired_candidate"}}
        self.science["candidate_comparison"]["single_polarity_groups"].append({
            "candidate_target_ids": ["T"], "target_id": "T", "method_id": "m", "reaction_id": "r",
            "members": [m], "status": "single_injection"})
        self.assertEqual(self.outcome(), "false_negative")
        m["counterpart_by_target"]["T"] = "no_detected_counterpart"
        self.assertEqual(self.outcome(), "true_positive")

    def test_overlap_rejected(self):
        self.labels["labels"].append({**copy.deepcopy(self.positive), "label_id": "L2", "rt_window_min": [1.01, 1.03]})
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.outcome()

    def test_cli_requires_locked_bytes_and_unique_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            labels, sci, out = [root / name for name in ("labels.json", "science.json", "out.json")]
            labels.write_text(json.dumps(self.labels), encoding="utf-8")
            sci.write_text(json.dumps(self.science), encoding="utf-8")
            script = Path(__file__).resolve().parents[1] / "scripts/evaluate_candidate_labels.py"
            def run(digest):
                return subprocess.run([sys.executable, str(script), str(sci), str(labels), "--labels-sha256",
                                       digest, "--out", str(out)], capture_output=True).returncode
            digest = hashlib.sha256(labels.read_bytes()).hexdigest()
            self.assertEqual(run("0" * 64), 2)
            self.assertFalse(out.exists())
            self.assertEqual(run(digest), 0)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["labels_sha256"], digest)
            self.assertEqual(run(digest), 2)
