# adapters/antigravity/_common.py
"""Shared plumbing for the Antigravity journal adapter.

Antigravity hands a hook one JSON object on stdin and expects one JSON object
on stdout. Whatever goes wrong, exit 0 and answer with the non-blocking reply
for the event: {} on Stop, the only event journal hooks.
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import journal_state as js  # noqa: E402

TAIL_BYTES = 262_144

# Same rule as the Claude adapter: a run of session_note.py with its `write`
# verb where a command starts, including a quoted plugin path and interpreter
# prefixes. Mentions of the writer do not count.
SESSION_NOTE_WRITE = re.compile(
    r"(?:^|[;&|(\n])\s*(?:(?:\w+=\S*|env|timeout\s+\d\S*)\s+)*"
    r"(?:\S*python3?(?:\s+-\S+)*\s+)?"
    r"(?:\"[^\"\n]*|'[^'\n]*|\S*)session_note\.py[\"']?\s+write\b")

# The captured edit and write tools, plus the other names Antigravity's own
# translation of Claude's Edit and Write matchers uses.
EDIT_TOOLS = frozenset({
    "edit_file",
    "write_file",
    "replace_file_content",
    "write_to_file",
    "multi_replace_file_content",
})


def disabled() -> bool:
    """JOURNAL_DISABLED=1 and nothing else means off."""
    return os.environ.get("JOURNAL_DISABLED") == "1"


def log(message: str) -> None:
    try:
        target = js.state_root() / "journal.log"
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
    except Exception:
        pass


def _tail_records(path: str, tail_bytes: int = TAIL_BYTES):
    """Parsed records from the tail of the Antigravity transcript, oldest
    first. Each line is one step object in the transcript's JSONL format."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - tail_bytes))
            chunk = fh.read().decode("utf-8", "ignore")
    except (OSError, TypeError, ValueError):
        return
    for line in chunk.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def _tool_calls(record: dict):
    calls = record.get("tool_calls")
    if not isinstance(calls, list):
        return
    for call in calls:
        if isinstance(call, dict):
            yield call


def _path(args: dict) -> str | None:
    for key in ("Path", "TargetFile", "file_path"):
        value = args.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _under(file_path, folder: Path | None) -> bool:
    """Whether `file_path` lies in `folder`, both resolved. False without a
    folder or a path, and for a path that cannot be resolved."""
    if folder is None or not file_path:
        return False
    try:
        return Path(str(file_path)).expanduser().resolve().is_relative_to(folder)
    except (OSError, RuntimeError, ValueError):
        return False


def commit_pattern(command: str | None) -> re.Pattern | None:
    """What a run of the vault's commit command looks like, or None.

    `command` is `vault.commit`, run as `COMMAND MESSAGE PATH...`; it changes
    files as `git commit` does.
    """
    if not command or not command.strip():
        return None
    return re.compile(r"(?:^|[;&|(\n])\s*" + re.escape(command.strip()) + r"\s")


def turns(transcript_path: str, commit: str | None = None,
          sessions: Path | None = None) -> list[dict]:
    """One dict per user turn: {"modified": bool, "journalled": bool}.

    A turn opens at a USER_INPUT step. PLANNER_RESPONSE steps carry the tool
    calls, each with a name and an args object; GENERIC steps are tool
    results and do not open a turn. The rules for what edits a file, commits
    or writes the session note are the journal's own; only the transcript
    shape and Antigravity's tool and argument names are this adapter's.
    """
    committed = commit_pattern(commit)
    out: list[dict] = []
    for record in _tail_records(transcript_path):
        kind = record.get("type")
        if kind == "USER_INPUT":
            out.append({"modified": False, "journalled": False})
            continue
        if kind != "PLANNER_RESPONSE" or not out:
            continue
        for call in _tool_calls(record):
            name = call.get("name")
            args = call.get("args")
            if not isinstance(args, dict):
                args = {}
            if name in EDIT_TOOLS:
                out[-1]["modified"] = True
                if _under(_path(args), sessions):
                    out[-1]["journalled"] = True
            elif name == "run_command":
                command = args.get("CommandLine")
                command = command if isinstance(command, str) else ""
                if "git commit" in command or (committed and committed.search(command)):
                    out[-1]["modified"] = True
                if SESSION_NOTE_WRITE.search(command):
                    out[-1]["journalled"] = True
    return out


def fallback(event) -> dict:
    """The non-blocking reply for an event: an empty {} on Stop and the
    other events, allow on PreToolUse."""
    return {"decision": "allow"} if event == "PreToolUse" else {}


def run(handler) -> None:
    """Read stdin JSON, run the handler, print one JSON object, exit 0.

    Malformed stdin, a non-object payload, a missing field and an exception
    in the handler all log if the hook logs and take the fail-open reply.
    """
    event = None
    output = None
    try:
        raw = sys.stdin.read()
        if disabled():
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except ValueError:
                payload = {}
            if isinstance(payload, dict):
                event = payload.get("hookEventName")
                cwd = payload.get("cwd")
            else:
                cwd = None
            js.record_standdown(cwd, Path(sys.argv[0]).stem, "disabled")
        else:
            payload = json.loads(raw) if raw.strip() else {}
            if not isinstance(payload, dict):
                raise ValueError("hook input is not a JSON object")
            event = payload.get("hookEventName")
            result = handler(payload)
            if result:
                output = result
    except BaseException:
        log(traceback.format_exc())
    if output is None:
        output = fallback(event)
    try:
        text = json.dumps(output)
    except BaseException:
        log(traceback.format_exc())
        text = json.dumps(fallback(event))
    try:
        print(text)
    except BaseException:
        pass
    raise SystemExit(0)
