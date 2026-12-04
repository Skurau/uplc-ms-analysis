"""Install, verify or roll back a local uplc-ms-analysis release using Python 3.11+."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4


NAME = "uplc-ms-analysis"
RECEIPT = ".uplc-install.json"
PACKAGE = ("SKILL.md", "README.md", "requirements.txt", "agents", "scripts", "references", "wheelhouse", "tests",
           "LICENSE", "LICENSE.md", "LICENSE.txt")


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def version(root):
    text = (root / "SKILL.md").read_text(encoding="utf-8-sig")
    parts = re.split(r"(?m)^---\s*$", text, maxsplit=2)
    if len(parts) != 3 or parts[0].strip() or not re.search(r"(?m)^name:\s*uplc-ms-analysis\s*$", parts[1]):
        raise ValueError(f"Not an {NAME} skill: {root}")
    match = re.search(r'''(?m)^\s+version:\s*["']?(\d+\.\d+\.\d+)["']?\s*$''', parts[1])
    if not match:
        raise ValueError(f"Missing release version: {root}")
    return match.group(1)


def inventory(root):
    files = {}
    for path in sorted(root.rglob("*")):
        if linked(path):
            raise ValueError(f"Linked files or directories cannot be copied safely: {path}")
        rel = path.relative_to(root)
        if path.is_file() and str(rel) != RECEIPT and "__pycache__" not in rel.parts and path.suffix != ".pyc":
            with path.open("rb") as stream:
                files[rel.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"version": version(root), "files": files}


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def matches_receipt(root, current):
    try:
        return load(root / RECEIPT) == current
    except (FileNotFoundError, ValueError):
        return False


def stage_release(source, stage):
    version(source)
    for required in ("scripts/first_analysis.py", "references", "requirements.txt"):
        if not (source / required).exists():
            raise ValueError(f"Incomplete release: missing {required}")
    selected = {name for name in PACKAGE if (source / name).exists()}

    def omitted(folder, names):
        included = set(names) & selected if Path(folder) == source else set(names)
        included = {n for n in included if n != "__pycache__" and not n.endswith(".pyc")}
        if any(linked(Path(folder) / name) for name in included):
            raise ValueError(f"Linked files or directories in release: {folder}")
        return set(names) - included

    shutil.copytree(source, stage, ignore=omitted)
    expected = inventory(stage)
    # Re-read source bytes independently of the staged copy.
    for relative, digest in expected["files"].items():
        with (source / relative).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Release changed while staging: {relative}")
    save(stage / RECEIPT, expected)
    return expected


def update(source, target, *, check=False, adopt=False, rollback=None):
    target = Path(target).expanduser().absolute()
    if target.is_symlink() or (target.exists() and (linked(target) or not target.is_dir() or (target / ".git").exists())):
        raise ValueError("Target is a link, a file or a Git checkout. Update the owning installation instead.")
    target = target.resolve()
    state_root = target.parent.parent / ".skill-updates" if target.parent.name == "skills" else target.parent / ".skill-updates"
    state = state_root / target.name
    if check:
        current = inventory(target)
        if not matches_receipt(target, current):
            raise ValueError("Installation has no matching receipt (version or file SHA-256 differs).")
        canonical = json.dumps(current, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        return f"Verified {current['version']} ({len(current['files'])} files): {target}\nInstallation SHA-256: {digest}"
    source = Path(source).expanduser().resolve()
    if rollback:
        if not re.fullmatch(r"\d{8}T\d{12}Z-[0-9a-f]{8}", rollback):
            raise ValueError("Use the exact backup ID printed during update.")
    elif source == target or source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError("Use a separate release folder and installation directory.")
    if any(p.is_symlink() or p.exists() and (linked(p) or not p.is_dir()) for p in (state, state_root)):
        raise ValueError("Invalid update state directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    lock = state / "update.lock"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        raise ValueError(f"Update lock already exists: {lock}") from None
    try:
        current = inventory(target) if target.exists() else None
        if current and not matches_receipt(target, current) and not adopt:
            raise ValueError("Existing installation is unmanaged or locally modified. Use --adopt to back it up first.")
        with TemporaryDirectory(dir=state, prefix="staging-") as scratch:
            stage = Path(scratch) / "skill"
            if rollback:
                backup = state / rollback
                expected = load(backup / "contents.json")
                if inventory(backup / "skill") != expected:
                    raise ValueError(f"Backup file hashes differ: {backup}")
                shutil.copytree(backup / "skill", stage)
            else:
                expected = stage_release(source, stage)
                if current and tuple(map(int, expected["version"].split("."))) < tuple(map(int, current["version"].split("."))):
                    raise ValueError("The supplied release is older. Use --rollback for a recorded backup.")
            if inventory(stage) != expected:
                raise ValueError("Staged files differ from the verified release or backup.")
            if not rollback and current == expected and matches_receipt(target, current):
                return f"Already installed {expected['version']}: {target}"
            backup_id = None
            if current:
                if inventory(target) != current:
                    raise ValueError("Installation changed during staging; retry after edits have finished.")
                backup_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ-") + uuid4().hex[:8]
                backup = state / backup_id
                backup.mkdir()
                save(backup / "contents.json", current)
                target.rename(backup / "skill")
            try:
                stage.rename(target)
            except BaseException:
                if backup_id and not target.exists():
                    (backup / "skill").rename(target)
                    (backup / "contents.json").unlink()
                    backup.rmdir()
                raise
        return f"Installed {expected['version']}: {target}" + (f"\nPrevious installation backup: {backup_id}" if backup_id else "")
    finally:
        lock.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1], help="Extracted release folder")
    parser.add_argument("--target", type=Path, default=Path.home() / ".agents" / "skills" / NAME)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true")
    action.add_argument("--rollback", metavar="BACKUP_ID")
    parser.add_argument("--adopt", action="store_true", help="Back up and replace existing unmanaged or modified files")
    args = parser.parse_args()
    try:
        print(update(args.source, args.target, check=args.check, adopt=args.adopt, rollback=args.rollback))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
