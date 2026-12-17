#!/usr/bin/env python3
"""Helpers shared by the Claude Code and Antigravity journal adapters.

The two adapters read different transcript shapes, but the rules for what
counts as journalled and as a change, the transcript tail reader, the
disabled switch and the hook log are the same.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import journal_state as js

TAIL_BYTES = 262_144

# What counts as journalled: the session note's writer run with its verb, or an
# edit to a file under the sessions folder, which `vault.area` places and the
# Stop hook hands to turns() resolved. The command has to stand where a
# command starts, at the beginning or after `&&`, `;`, `|`, a parenthesis or a
# newline, with the verb right after the script. Anything looser counts a
# session that greps for the command, prints the script or asks it for --help,
# which is what a session working on this skill does all day.
#
# The interpreter may be named by a path, and the script by a quoted one, as
# a plugin's SKILL.md writes it from ${CLAUDE_SKILL_DIR}; a quoted path may
# hold a space. In front of it may stand environment assignments (`A=1`),
# `env` and `timeout N`, in any order and number.
SESSION_NOTE_WRITE = re.compile(
    r"(?:^|[;&|(\n])\s*(?:(?:\w+=\S*|env|timeout\s+\d\S*)\s+)*"
    r"(?:\S*python3?(?:\s+-\S+)*\s+)?"
    r"(?:\"[^\"\n]*|'[^'\n]*|\S*)session_note\.py[\"']?\s+write\b")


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
    """Parsed records from the tail of the transcript, oldest of the window first.

    Only the tail is read: transcripts reach megabytes and this runs on every
    turn end. Oldest-first because turn structure only reads forwards. Each
    line is one JSON object; a malformed line or a non-object is skipped.
    """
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
    files as `git commit` does. Matched where a command starts and followed
    by a blank, so a session that greps for it or runs a longer name does
    not count.
    """
    if not command or not command.strip():
        return None
    return re.compile(r"(?:^|[;&|(\n])\s*" + re.escape(command.strip()) + r"\s")
