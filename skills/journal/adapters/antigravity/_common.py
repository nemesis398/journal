# adapters/antigravity/_common.py
"""Shared plumbing for the Antigravity journal adapter.

Antigravity hands a hook one JSON object on stdin and expects one JSON object
on stdout. Whatever goes wrong, exit 0 and answer with the non-blocking reply
for the event: {} on Stop, the only event journal hooks.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import journal_state as js  # noqa: E402
from adapter_common import (  # noqa: E402
    LOG_NUDGE,  # noqa: F401
    _tail_records,
    _under,
    command_journals,
    commands_of,
    commit_pattern,
    disabled,
    log,
)

# The captured edit and write tools, plus the other names Antigravity's own
# translation of Claude's Edit and Write matchers uses.
EDIT_TOOLS = frozenset({
    "edit_file",
    "write_file",
    "replace_file_content",
    "write_to_file",
    "multi_replace_file_content",
})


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


def turns(transcript_path: str, commit: str | None = None,
          sessions: Path | None = None, log_mode: bool = False,
          cwd: str | None = None) -> list[dict]:
    """One dict per user turn: {"modified": bool, "journalled": bool}.

    A turn opens at the user's own USER_INPUT step, whose source is
    USER_EXPLICIT; an injected USER_INPUT step does not open one.
    PLANNER_RESPONSE steps carry the tool calls, each with a name and an args
    object; GENERIC steps are tool results and do not open a turn. The rules
    for what edits a file, commits or writes the session note are the
    journal's own; only the transcript shape and Antigravity's tool and
    argument names are this adapter's. With `log_mode`, `sessions` is the
    folder of the log, and the log's writer or a shell append to a file there
    counts. `cwd` is where a command starts when its `Cwd` does not say.
    """
    committed = commit_pattern(commit)
    out: list[dict] = []
    for record in _tail_records(transcript_path):
        kind = record.get("type")
        if kind == "USER_INPUT":
            if record.get("source") == "USER_EXPLICIT":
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
                if "git commit" in command or (committed and committed.search(commands_of(command))):
                    out[-1]["modified"] = True
                start = args.get("Cwd")
                if command_journals(command, sessions, log_mode,
                                    start if isinstance(start, str) and start else cwd):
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
