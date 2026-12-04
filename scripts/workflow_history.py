"""Audit independent preparation from one original input tree through local clarification rounds."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
from uuid import UUID, uuid4


SCHEMA = "uplc-workflow-history-v1"
FILENAME = "workflow_history.json"
GENERATED = {FILENAME, "input_review.json", "run_receipt.json", "scientific.json"}


def digest(data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def valid_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def check_link(path):
    mode = path.lstat()
    if stat.S_ISLNK(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Linked input is outside the whole-workflow contract: {path}")
    return mode


def source_root(source):
    path = Path(source).absolute()
    for parent in (*reversed(path.parents), path):
        check_link(parent)
    root = path.resolve(strict=True)
    if not root.is_dir() or root.suffix.casefold() == ".raw":
        raise ValueError("Supply a dedicated original input directory containing the acquisitions and supporting files.")
    return root


def inventory(root):
    """Record case-preserving POSIX relative names in lexical order, including empty directories."""
    pending, rows = [root], []
    while pending:
        directory = pending.pop()
        members = list(directory.iterdir())
        names = {m.name.casefold() for m in members}
        if {"run_receipt.json", "scientific.json"} <= names:
            raise ValueError(f"Generated run artifacts in original inputs: {directory}. Keep run outputs outside the input tree.")
        for member in members:
            mode = check_link(member)
            name = member.relative_to(root).as_posix()
            if stat.S_ISDIR(mode.st_mode):
                rows.append({"path": name, "type": "directory"})
                pending.append(member)
            elif stat.S_ISREG(mode.st_mode):
                if member.name.casefold() in GENERATED:
                    try:
                        with member.open(encoding="utf-8-sig") as stream:
                            metadata = json.load(stream)
                    except (UnicodeError, json.JSONDecodeError):
                        metadata = None
                    if isinstance(metadata, dict) and (metadata.get("schema") in
                        ("uplc-input-review-v1", "uplc-first-analysis-v1", SCHEMA) or
                        {"run_id", "engine_sha256", "scientific_sha256"} <= metadata.keys()
                    ):
                        raise ValueError(f"Generated run artifact in original inputs: {name}. Keep run outputs outside the input tree.")
                with member.open("rb") as stream:
                    sha = hashlib.file_digest(stream, "sha256").hexdigest()
                after = check_link(member)
                if (after.st_size, after.st_mtime_ns, after.st_ino) != (mode.st_size, mode.st_mtime_ns, mode.st_ino):
                    raise ValueError(f"Original input changed while hashing: {name}")
                rows.append({"path": name, "type": "file", "size": mode.st_size, "sha256": sha})
            else:
                raise ValueError(f"Unsupported original input entry: {name}")
    return sorted(rows, key=lambda r: r["path"])


def verify_sources(history, source):
    root = source_root(source)
    if str(root) != history["source_root"]:
        raise ValueError("Use this workstation's original input directory for every round.")
    now = inventory(root)
    if now != history["inventory"]:
        before = {r["path"]: r for r in history["inventory"]}
        after = {r["path"]: r for r in now}
        changed = next(k for k in sorted(before.keys() | after.keys()) if before.get(k) != after.get(k))
        raise ValueError(f"Original input inventory changed at {changed}; start a new session for revised files.")


def header_digest(history):
    return digest({k: v for k, v in history.items() if k not in {"inventory", "rounds", "head_sha256"}})


def verify_uuid(value):
    if not isinstance(value, str) or UUID(value).version != 4 or str(UUID(value)) != value:
        raise ValueError("Invalid workflow session or round ID.")


def begin(source, out, prompt, machine_id, engine_hashes, previous=None):
    root = source_root(source)
    if Path(out).resolve().is_relative_to(root):
        raise ValueError("Whole-workflow output must be outside the original input directory.")
    if not valid_digest(machine_id):
        raise ValueError("This workstation lacks a verifiable machine ID for the whole-workflow check.")
    if (not isinstance(engine_hashes, dict) or "first_analysis.py" not in engine_hashes
            or not all(valid_digest(v) for v in engine_hashes.values())):
        raise ValueError("Missing engine fingerprints for whole-workflow preparation.")
    if previous is not None:
        validate_history(previous)
        last = previous["rounds"][-1]
        if last["review"]["status"] == "ready" and not last["prepare_only"]:
            raise ValueError("This workflow already entered analysis. Start a new independent session.")
        if machine_id != previous["machine_id"] or engine_hashes != previous["engine_sha256"]:
            raise ValueError("The previous workflow round belongs to a different workstation or engine.")
        if prompt is not None and prompt != previous["prompt"]:
            raise ValueError("Original request changed. Use the original request and record the new reply separately.")
        verify_sources(previous, root)
        return deepcopy(previous)
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("An original request is required for the first whole-workflow round.")
    rows = inventory(root)
    history = {"schema": SCHEMA, "session_id": str(uuid4()), "machine_id": machine_id, "source_root": str(root),
               "engine_sha256": dict(engine_hashes), "prompt": prompt, "inventory": rows, "inventory_sha256": digest(rows),
               "rounds": []}
    history["head_sha256"] = header_digest(history)
    return history


def combined_prompt(history, answer=None):
    parts = [history["prompt"], *(r["answer"] for r in history["rounds"] if r["answer"] is not None)]
    if answer is not None:
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("The clarification reply must contain the user's original text.")
        parts.append(answer)
    return "\n\n".join(parts)


def append_round(history, review, *, answer=None, evidence=None, requested_tasks=None, prepare_only=False):
    updated = deepcopy(history)
    row = {"round_id": str(uuid4()), "previous_sha256": history["head_sha256"], "answer": answer,
           "evidence": deepcopy(evidence), "requested_tasks": deepcopy(requested_tasks), "review": deepcopy(review),
           "prepare_only": prepare_only}
    row["sha256"] = digest(row)
    updated["rounds"].append(row)
    updated["head_sha256"] = row["sha256"]
    validate_history(updated)
    return updated


def validate_history(history):
    if not isinstance(history, dict) or history.get("schema") != SCHEMA:
        raise ValueError("Unrecognized whole-workflow history.")
    if (not isinstance(history.get("prompt"), str) or not history["prompt"].strip()
            or not isinstance(history.get("source_root"), str) or not history["source_root"]
            or not valid_digest(history.get("machine_id"))):
        raise ValueError("Incomplete workflow identity or original request.")
    verify_uuid(history.get("session_id"))
    engines = history.get("engine_sha256")
    if (not isinstance(engines, dict) or "first_analysis.py" not in engines
            or not all(valid_digest(v) for v in engines.values())):
        raise ValueError("Incomplete whole-workflow engine fingerprints.")
    rows = history.get("inventory")
    if not isinstance(rows, list) or digest(rows) != history.get("inventory_sha256"):
        raise ValueError("Original input inventory digest mismatch.")
    names = set()
    for row in rows:
        name = row.get("path") if isinstance(row, dict) else None
        if (not isinstance(name, str) or not name or PurePosixPath(name).as_posix() != name
                or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or name == "."
                or "\\" in name or name.casefold() in names):
            raise ValueError(f"Invalid or nonportable workflow inventory path: {name}")
        names.add(name.casefold())
        if (row.get("type") not in {"directory", "file"} or row["type"] == "file" and
                (type(row.get("size")) != int or row["size"] < 0 or not valid_digest(row.get("sha256")))):
            raise ValueError(f"Incomplete workflow inventory entry: {name}")
    if [r["path"] for r in rows] != sorted(r["path"] for r in rows):
        raise ValueError("Unordered whole-workflow inventory.")
    rounds = history.get("rounds")
    if not isinstance(rounds, list) or not rounds:
        raise ValueError("No recorded preparation rounds.")
    ids, previous_hash, previous = {history["session_id"]}, header_digest(history), None
    prompt = history["prompt"]
    for entry in rounds:
        if not isinstance(entry, dict) or not {"answer", "evidence", "requested_tasks", "review"} <= entry.keys():
            raise ValueError("Incomplete workflow preparation round.")
        verify_uuid(entry.get("round_id"))
        if entry["round_id"] in ids or type(entry.get("prepare_only")) != bool:
            raise ValueError("Reused round ID or invalid workflow mode.")
        ids.add(entry["round_id"])
        if entry.get("previous_sha256") != previous_hash or entry.get("sha256") != digest(
            {k: v for k, v in entry.items() if k != "sha256"}
        ):
            raise ValueError("Workflow round digest chain mismatch.")
        answer = entry["answer"]
        if answer is not None:
            if previous is None or not isinstance(answer, str) or not answer.strip():
                raise ValueError("Clarification replies belong to subsequent workflow rounds.")
            prompt += "\n\n" + answer
        if previous is not None and previous["review"]["status"] == "ready" and not previous["prepare_only"]:
            raise ValueError("Workflow continued after entering analysis.")
        review = entry["review"]
        if (not isinstance(review, dict) or review.get("schema") != "uplc-input-review-v1"
                or review.get("status") not in {"ready", "needs_information"} or review.get("prompt") != prompt):
            raise ValueError("Round review differs from its original request and clarification replies.")
        if review["status"] == "ready" and (
            not isinstance(review.get("fields"), dict) or not review.get("tasks") or review.get("conflicts")
            or digest(review["fields"]) != review.get("method_input_sha256")
        ):
            raise ValueError("Ready round lacks a consistent normalized input review.")
        if entry["evidence"] is not None and not isinstance(entry["evidence"], list):
            raise ValueError("Invalid local evidence record.")
        if entry["requested_tasks"] is not None and not isinstance(entry["requested_tasks"], list):
            raise ValueError("Invalid local task record.")
        previous, previous_hash = entry, entry["sha256"]
    if history.get("head_sha256") != previous_hash:
        raise ValueError("Whole-workflow history head mismatch.")
