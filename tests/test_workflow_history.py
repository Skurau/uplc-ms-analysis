from copy import deepcopy
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from workflow_history import append_round, begin, combined_prompt, digest, validate_history, verify_sources


class WorkflowHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.source, self.out = base / "original", base / "out"
        raw = self.source / "Plate" / "S01.raw"
        raw.mkdir(parents=True)
        (raw / "FUNC001.DAT").write_bytes(b"original numeric data")
        (self.source / "empty").mkdir()
        (self.source / "worksheet.txt").write_bytes(b"lab record")
        (self.source / "batch.json").write_text('{"samples":[]}', encoding="utf-8")
        self.machine, self.engine = digest("computer1"), {"first_analysis.py": digest("code")}

    def start(self, source=None, previous=None, machine=None):
        return begin(source or self.source, self.out, "original request", machine or self.machine, self.engine, previous)

    def record(self, history, ready=False, answer=None, prepare_only=False, evidence=None):
        review = {"schema": "uplc-input-review-v1", "status": "ready" if ready else "needs_information",
                  "prompt": combined_prompt(history, answer), "clarification": "" if ready else "Which method?",
                  "source": history["source_root"], "tasks": ["feature_tracking"] if ready else [],
                  "fields": {"tasks": ["feature_tracking"], "samples": []} if ready else {}, "conflicts": []}
        review["method_input_sha256"] = digest(review["fields"]) if ready else None
        return append_round(history, review, answer=answer, evidence=evidence, prepare_only=prepare_only)

    def test_pending_to_ready_to_analysis_retains_original_dialogue_and_local_review(self):
        initial = self.start()
        pending = self.record(initial)
        reply = "Method LC1.\nUse all recorded channels.\n"
        evidence = [{"source": "worksheet.txt line 1", "quote": "Lab record", "values": {"method_id": "LC1"}}]
        ready = self.record(self.start(previous=pending), ready=True, answer=reply, prepare_only=True, evidence=evidence)
        final = self.record(self.start(previous=ready), ready=True, evidence=evidence)
        self.assertEqual(final["prompt"], "original request")
        self.assertEqual(ready["rounds"][0], pending["rounds"][0])
        self.assertEqual(final["rounds"][1]["answer"], reply)
        self.assertEqual(combined_prompt(final), "original request\n\n" + reply)
        self.assertEqual(final["rounds"][-1]["evidence"], evidence)
        self.assertEqual(final["head_sha256"], final["rounds"][-1]["sha256"])
        validate_history(final)
        with self.assertRaisesRegex(ValueError, "already entered analysis"):
            self.start(previous=final)
        self.assertEqual(initial["rounds"], [])

    def test_hashes_cover_notes_raw_members_and_case_preserving_tree_not_absolute_paths(self):
        first = self.start()
        self.assertEqual([r["path"] for r in first["inventory"]],
                         ["Plate", "Plate/S01.raw", "Plate/S01.raw/FUNC001.DAT", "batch.json", "empty", "worksheet.txt"])
        copy = self.out.parent / "copy"
        shutil.copytree(self.source, copy)
        second = self.start(source=copy, machine=digest("computer2"))
        self.assertEqual(first["inventory_sha256"], second["inventory_sha256"])
        self.assertNotEqual(first["session_id"], second["session_id"])
        pending = self.record(first)
        with self.assertRaisesRegex(ValueError, "original input directory"):
            self.start(source=copy, previous=pending)
        with self.assertRaisesRegex(ValueError, "different workstation"):
            self.start(previous=pending, machine=digest("computer2"))
        for rel in ("worksheet.txt", "Plate/S01.raw/FUNC001.DAT"):
            p = self.source / rel
            original = p.read_bytes()
            p.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed at " + rel):
                verify_sources(pending, self.source)
            p.write_bytes(original)

    def test_digest_detects_changed_rounds_original_prompt_and_removed_rounds(self):
        first = self.record(self.start())
        history = self.record(first, ready=True, answer="LC1")
        for branch in ("reply", "review", "prompt", "deleted", "inventory"):
            changed = deepcopy(history)
            if branch == "reply":
                changed["rounds"][1]["answer"] = "LC2"
            elif branch == "review":
                changed["rounds"][0]["review"]["clarification"] = "different?"
            elif branch == "prompt":
                changed["prompt"] = "new request"
            elif branch == "deleted":
                changed["rounds"].pop(0)
            elif branch == "inventory":
                changed["inventory"].pop()
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                validate_history(changed)

    def test_generated_run_nested_output_and_inaccessible_files_are_blocked(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            begin(self.source, self.source / "out", "request", self.machine, self.engine)
        old = self.source / "prior"
        old.mkdir()
        (old / "input_review.json").write_text('{"schema":"uplc-input-review-v1"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Generated run artifact"):
            self.start()
        (old / "input_review.json").unlink()
        (old / "scientific.json").write_text('{"lab_notes":"original"}', encoding="utf-8")
        self.assertIn("prior/scientific.json", [r["path"] for r in self.start()["inventory"]])
        with patch("pathlib.Path.open", side_effect=PermissionError("unable to read file")), self.assertRaises(PermissionError):
            self.start()

    def test_link_is_rejected_before_reading_referenced_directory(self):
        outside = self.out.parent / "unrelated"
        outside.mkdir()
        (outside / "notes.txt").write_bytes(b"outside")
        link = self.source / "link"
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Linked input"):
            self.start()
