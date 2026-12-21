# adapters/claude/_common.py
"""Shared plumbing for the Claude Code journal adapter.

The one rule: whatever goes wrong, exit 0 and stay quiet. A hook that raises
blocks a turn, and a journal entry is not worth a broken session.

The transcript readers below read a Claude Code protocol, the session's
JSONL transcript, and import nothing from another plugin, so this one keeps
working on its own. The goal_status records are read for `met` alone; see
goal_is_active.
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


def _goal_state(record: dict) -> bool | None:
    if not isinstance(record, dict):
        return None
    attachment = record.get("attachment")
    if not isinstance(attachment, dict):
        return None
    if attachment.get("type") != "goal_status":
        return None
    met = attachment.get("met")
    if not isinstance(met, bool):
        return None
    return not met


def goal_is_active(transcript_path: str) -> bool:
    """Whether the most recent goal_status attachment shows a live goal.

    False whenever nothing in the tail carries one, which degrades to the
    behavior from before this skill knew about /goal rather than guessing.
    """
    state = False
    for record in _tail_records(transcript_path):
        opinion = _goal_state(record)
        if opinion is not None:
            state = opinion
    return state


def _tool_uses(record: dict):
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            yield block


def turns(transcript_path: str, commit: str | None = None,
          sessions: Path | None = None, log_mode: bool = False,
          cwd: str | None = None) -> list[dict]:
    """One dict per user turn: {"modified": bool, "journalled": bool}.

    A turn is the stretch between two real user messages, so a tool result
    does not open a new one. This is what "the last two turns changed
    nothing" is measured against. `commit` is the vault's commit command
    (`vault.commit`), when one is set. `sessions` is the resolved folder of
    the session notes; an edit under it counts as journalled, and without it
    only a run of the writer does. With `log_mode` it is the folder of the
    log, and the log's writer or a shell append to a file there counts.
    `cwd` is where a command starts when its record does not say.
    """
    committed = commit_pattern(commit)
    out: list[dict] = []
    for record in _tail_records(transcript_path):
        if record.get("type") == "user":
            message = record.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            is_result = isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "tool_result"
                for b in content)
            if not is_result:
                out.append({"modified": False, "journalled": False})
            continue
        if record.get("type") != "assistant" or not out:
            continue
        for block in _tool_uses(record):
            name = block.get("name")
            args = block.get("input") or {}
            if name in ("Edit", "Write", "NotebookEdit"):
                out[-1]["modified"] = True
                if _under(args.get("file_path"), sessions):
                    out[-1]["journalled"] = True
            elif name == "Bash":
                command = str(args.get("command", ""))
                if "git commit" in command or (committed and committed.search(commands_of(command))):
                    out[-1]["modified"] = True
                if command_journals(command, sessions, log_mode, record.get("cwd") or cwd):
                    out[-1]["journalled"] = True
    return out


def is_interactive(transcript_lines) -> bool:
    """Whether the newest record carrying `entrypoint` says "cli".

    `transcript_lines` are the transcript's parsed records, oldest first, as
    `_tail_records` yields them. Claude Code stamps `entrypoint` on every user,
    assistant, attachment and system record: "cli" in an interactive session,
    "sdk-cli" under `claude -p` (measured 2026-10-17 over 239 transcripts: 211
    and 28). The newest one decides, because a resume can run the same
    transcript the other way. No record with the key, which covers an empty or
    unreadable transcript, reads as headless: a nudge nobody reads costs a
    turn, and a nudge missed costs nothing.
    """
    entrypoint = None
    for record in transcript_lines:
        if isinstance(record, dict) and "entrypoint" in record:
            entrypoint = record["entrypoint"]
    return entrypoint == "cli"


def emit(event: str, context: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": context}}


def run(handler) -> None:
    """Read stdin JSON, run the handler, print its dict, exit 0 no matter what."""
    try:
        raw = sys.stdin.read()
        if disabled():
            try:
                cwd = (json.loads(raw) if raw.strip() else {}).get("cwd")
            except ValueError:
                cwd = None
            js.record_standdown(cwd, Path(sys.argv[0]).stem, "disabled")
        else:
            payload = json.loads(raw) if raw.strip() else {}
            result = handler(payload)
            if result:
                print(json.dumps(result))
    except BaseException:
        log(traceback.format_exc())
    raise SystemExit(0)
