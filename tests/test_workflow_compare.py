import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from check_delivery import tracking_report
from compare_runs import record_digest, whole_workflow_diff
from workflow_history import append_round, begin, combined_prompt


def save(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


class WorkflowCompareTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sources = []
        for i in range(2):
            source = self.root / f"source-{i}"
            member = source / "plate" / "S.raw" / "FUNC001.DAT"
            member.parent.mkdir(parents=True)
            member.write_bytes(b"synthetic fixture")
            self.sources.append(source)
        self.engine = {"first_analysis.py": "a" * 64}
        self.prompt = "Track unknown peaks"
        self.member_digest = hashlib.sha256(b"synthetic fixture").digest()
        self.raw_sha = hashlib.sha256(b"FUNC001.DAT" + bytes([0]) + self.member_digest).hexdigest()

    def run_files(self, i, status="complete", *, answer="method LC", missing="method_id", machine=None,
                  condition=30, channel="UV", raw_sha=None, no_report=False, head=None, omit_task=False,
                  tasks=None, requested_tasks=None, source_issue=None):
        path = self.root / str(uuid4())
        path.mkdir()
        host = machine or str(i + 1) * 64
        history = begin(self.sources[i], path, self.prompt, host, self.engine)
        tasks = tasks or ["feature_tracking"]
        sample = {"sample_id": "S", "injection_id": "I", "role": "reaction", "method_id": "LC",
                  "conditions": {"temperature_C": condition}}
        fields = {"tasks": sorted(tasks), "samples": [dict(sample, format="raw")]}
        pending = {"schema": "uplc-input-review-v1", "prompt": self.prompt, "tasks": tasks,
                   "status": "needs_information", "fields": {"tasks": sorted(tasks)}, "conflicts": [],
                   "preflight": {"feature_tracking": {"missing": [{"scope": "I", "item": missing,
                                "action": f"wording {i}"}]}}, "clarification": f"wording {i}"}
        if source_issue is not None:
            pending.update(tasks=[], preflight={}, source_issue={"scope": "batch", "item": "input_source",
                                                                "reason": source_issue})
            del pending["fields"]
        history = append_round(history, pending, requested_tasks=requested_tasks)
        review = pending
        if status != "needs_information":
            review = {"schema": "uplc-input-review-v1", "prompt": combined_prompt(history, answer), "tasks": tasks,
                      "status": "ready", "fields": fields, "method_input_sha256": record_digest(fields),
                      "source_inventory_paths": {"I": "plate/S.raw"}, "preflight": {"feature_tracking": {"missing": []}}}
            history = append_round(history, review, answer=answer, requested_tasks=requested_tasks,
                                   prepare_only=status == "prepared_only")
        save(path / "workflow_history.json", history)
        save(path / "input_review.json", review)
        if status in ("needs_information", "prepared_only"):
            return path
        raw_sha = raw_sha or self.raw_sha
        tracking = {"schema_version": 1, "task": "feature_tracking", "conditions": {"I": {}},
                    "observations": [], "groups": [], "matrix": [], "comparisons": []}
        science = {"schema": "uplc-first-analysis-v1", "status": status, "task": tasks,
                   "samples": [sample], "inputs": [{"injection_id": "I", "source_sha256": raw_sha}],
                   "observations": [], "failures": [], "coverage": [{"injection_id": "I", "channel_id": channel,
                   "status": "acquired"}], "tracking": {} if omit_task else tracking, "target_screen": {},
                   "selection": {"status": "not_requested"}, "limitations": []}
        if not no_report:
            (path / "tracking_report.md").write_text(tracking_report(tracking), encoding="utf-8")
        save(path / "batch.json", fields)
        save(path / "scientific.json", science)
        receipt = {"machine_id": host, "run_id": str(uuid4()), "workflow_session_id": history["session_id"],
                   "workflow_round_id": history["rounds"][-1]["round_id"], "workflow_head_sha256": head or history["head_sha256"],
                   "prompt": review["prompt"], "engine_sha256": self.engine, "method_input_sha256": record_digest(fields),
                   "scientific_sha256": record_digest(science), "language": "en", "raw_sources": {"I": raw_sha},
                   "python": {"version": "3.11", "implementation": "CPython"}, "software": {"numpy": "test", "scipy": "test"},
                   "reader_dlls": {"I": {"DAC": {"sha256": "f" * 64}}},
                   "artifacts_sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in path.iterdir()}}
        save(path / "run_receipt.json", receipt)
        return path

    def test_complete_with_independent_rounds_and_different_question_wording(self):
        a, b = self.run_files(0), self.run_files(1)
        out = subprocess.run([sys.executable, "-B", str(SCRIPTS / "compare_runs.py"), "--whole-workflow", a, b],
                             capture_output=True, check=True)
        result = json.loads(out.stdout)
        self.assertEqual((result["status"], result["exit_code"]), ("verified", 0))
        self.assertEqual(result["reference"]["rounds"], 2)

    def test_both_pending_and_different_questions_or_normalization(self):
        a = self.run_files(0, "needs_information")
        equivalent = whole_workflow_diff(a, self.run_files(1, "needs_information"))
        self.assertEqual((equivalent["status"], equivalent["exit_code"]), ("needs_information", 2))
        diff = whole_workflow_diff(a, self.run_files(1, "needs_information", missing="conditions"))
        self.assertEqual(diff["stage"], "clarification")
        self.assertEqual((diff["first_difference"]["reference"], diff["first_difference"]["comparison"]),
                         ("method_id", "conditions"))
        a = self.run_files(0)
        diff = whole_workflow_diff(a, self.run_files(1, condition=70))
        self.assertEqual((diff["status"], diff["stage"], diff["exit_code"]), ("different", "normalization", 1))
        self.assertEqual(diff["first_difference"]["reference"], 30)
        self.assertEqual(whole_workflow_diff(a, self.run_files(1, answer="different"))["exit_code"], 2)
        diff = whole_workflow_diff(a, self.run_files(1, channel="MS"))
        self.assertEqual((diff["status"], diff["stage"], diff["exit_code"]), ("different", "channels", 1))

    def test_copy_incomplete_delivery_and_false_raw_provenance(self):
        a = self.run_files(0)
        for run in (a, self.run_files(1, head="b" * 64), self.run_files(1, raw_sha="c" * 64),
                    self.run_files(1, no_report=True), self.run_files(1, omit_task=True),
                    self.run_files(1, "prepared_only"), self.run_files(1, "partial")):
            with self.subTest(path=run):
                self.assertNotEqual(whole_workflow_diff(a, run)["exit_code"], 0)
        wrong = whole_workflow_diff(self.run_files(0, raw_sha="e" * 64), self.run_files(1, raw_sha="e" * 64))
        self.assertIn("original input inventory", wrong["comparison_error"])
        new = self.sources[1] / "unused.raw"
        new.mkdir()
        self.assertEqual(whole_workflow_diff(a, self.run_files(1))["exit_code"], 2)

    def test_explicit_or_inferred_same_task_and_source_error_comparison(self):
        a = self.run_files(0)
        self.assertEqual(whole_workflow_diff(a, self.run_files(1, requested_tasks=["feature_tracking"]))["exit_code"], 0)
        diff = whole_workflow_diff(a, self.run_files(1, tasks=["known_target"], requested_tasks=["known_target"]))
        self.assertEqual((diff["stage"], diff["exit_code"]), ("task", 1))
        order = ["feature_tracking", "known_target"]
        result = whole_workflow_diff(self.run_files(0, "prepared_only", tasks=order),
                                     self.run_files(1, "prepared_only", tasks=order[::-1], requested_tasks=order[::-1]))
        self.assertEqual(result["status"], "prepared_only")
        a = self.run_files(0, "needs_information", source_issue="FileNotFoundError")
        same = whole_workflow_diff(a, self.run_files(1, "needs_information", source_issue="FileNotFoundError"))
        self.assertEqual(same["status"], "needs_information")
        self.assertEqual(same["reference"]["pending"][0]["item"], "input_source")
        different = whole_workflow_diff(a, self.run_files(1, "needs_information", source_issue="ValueError"))
        self.assertEqual((different["stage"], different["exit_code"]), ("clarification", 1))


if __name__ == "__main__":
    unittest.main()
