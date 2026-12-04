from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from update_skill import NAME, RECEIPT, update


class UpdateSkillTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.target = root / "agent" / "skills" / NAME
        self.releases = []
        for version in ("0.8.0", "0.9.0"):
            release = root / version
            (release / "references").mkdir(parents=True)
            (release / "scripts").mkdir()
            (release / "scripts" / "first_analysis.py").write_text("# " + version, encoding="utf-8")
            (release / "requirements.txt").touch()
            (release / "SKILL.md").write_text(f'---\nname: {NAME}\nmetadata:\n  version: "{version}"\n---\n')
            self.releases.append(release)
        self.old, self.new = self.releases
        self.state = self.target.parents[1] / ".skill-updates" / NAME

    def test_cli_upgrade_noop_verify_and_rollback(self):
        def command(source, *args):
            proc = subprocess.run([sys.executable, "-B", str(SCRIPTS / "update_skill.py"), "--source", str(source),
                                   "--target", str(self.target), *args], text=True, capture_output=True, check=True)
            return proc.stdout.strip()
        self.assertIn("0.8.0", command(self.old))
        latest = command(self.new)
        backup = latest.split("Previous installation backup: ")[1]
        self.assertIn("Already installed", command(self.new))
        self.assertEqual([d.name for d in self.state.iterdir()], [backup])
        self.assertIn("Verified 0.9.0", command(self.new, "--check"))
        command(self.new, "--rollback", backup)
        self.assertIn("Verified 0.8.0", command(self.new, "--check"))
        self.assertIn("0.8.0", (self.target / "scripts" / "first_analysis.py").read_text())

    def test_unmanaged_and_changed_files_need_adoption_and_are_restorable(self):
        update(self.old, self.target)
        (self.target / RECEIPT).unlink()
        custom = self.target / "local.txt"
        custom.write_text("lab settings")
        with self.assertRaisesRegex(ValueError, "adopt"):
            update(self.new, self.target)
        backup = update(self.new, self.target, adopt=True).split("Previous installation backup: ")[1]
        self.assertFalse(custom.exists())
        self.assertEqual((self.state / backup / "skill" / custom.name).read_text(), "lab settings")
        (self.target / "requirements.txt").write_text("local requirement")
        with self.assertRaisesRegex(ValueError, "differs"):
            update(self.new, self.target, check=True)
        with self.assertRaisesRegex(ValueError, "modified"):
            update(self.new, self.target, rollback=backup)
        update(self.new, self.target, rollback=backup, adopt=True)
        self.assertEqual(custom.read_text(), "lab settings")
        self.assertFalse((self.target / RECEIPT).exists())

    def test_damaged_backup_and_unrelated_or_git_target_rejected(self):
        update(self.old, self.target)
        marker = self.target / ".git"
        marker.mkdir()
        with self.assertRaisesRegex(ValueError, "Git"):
            update(self.new, self.target, adopt=True)
        marker.rmdir()
        backup = update(self.new, self.target).split("Previous installation backup: ")[1]
        (self.state / backup / "skill" / "requirements.txt").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "Backup file hashes"):
            update(self.new, self.target, rollback=backup)
        self.assertIn("Verified 0.9.0", update(self.new, self.target, check=True))
        other = self.target.parent / "unrelated"
        other.mkdir()
        (other / "notes.txt").write_text("personal")
        with self.assertRaises(FileNotFoundError):
            update(self.new, other, adopt=True)
        self.assertEqual((other / "notes.txt").read_text(), "personal")

    def test_failed_swap_restores_the_previous_installation(self):
        update(self.old, self.target)
        rename = Path.rename
        def unavailable(path, target):
            if path.name == "skill" and path.parent.name.startswith("staging-"):
                raise PermissionError("target locked")
            return rename(path, target)
        with patch.object(Path, "rename", unavailable), self.assertRaises(PermissionError):
            update(self.new, self.target)
        self.assertIn("Verified 0.8.0", update(self.new, self.target, check=True))
        self.assertFalse(list(self.state.iterdir()))


if __name__ == "__main__":
    unittest.main()
