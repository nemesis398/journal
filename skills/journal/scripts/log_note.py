#!/usr/bin/env python3
"""Add one line to the day's log in the vault. Composes nothing.

    log_note.py add --line TEXT [--date YYYY-MM-DD] [--time HH:MM] [--dry-run]

Appends `- HH:MM TEXT` to `<vault.root>/<journal.log>/Log YYYY-MM-DD – HOST.md`
and prints the note's path. HOST is the machine's short name in lowercase, so
two machines never write into one note, and without `--time` the time is the
local time of the write. A new note gets its frontmatter first.

Exit 0 on a write, 2 on input it refuses, 3 outside an attended session, the
same rules session_note.py holds. Only one of the two writes: this one while
`journal.log` is set, session_note.py while it is not.

Stdlib only.
"""
from __future__ import annotations

import fcntl
import os
import re
import socket
import sys
import tempfile
import unicodedata
from datetime import date, datetime
from pathlib import Path

import daily_note as dn
import session_note as sn
import skill_values as sv

MAX_LINE = 500
# Control characters, the two Unicode line breaks, and the stand-ins for bytes
# of the command line that are not UTF-8.
_REFUSED = {"Cc", "Zl", "Zp", "Cs"}
# What a sync tool puts between a note's name and `.md` in the copy it keeps
# of the other side: ` (conflicted copy DATE)`, `.sync-conflict-DATE`,
# `_conflict-DATE`, or a translation. The first character ends the note's own
# name, so the copy of a note with a longer name is not taken for this one's.
_CONFLICT = re.compile(r"[ ._(].*(?:conflict|konflikt|conflit)", re.I)
# HH:MM in ASCII digits, matched whole; `\d` and `$` would match more.
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def host() -> str:
    return socket.gethostname().split(".")[0].lower()


def checked_line(text: str) -> str:
    """`text` trimmed, or ValueError when it is not one plain line."""
    if any(unicodedata.category(char) in _REFUSED for char in text):
        raise ValueError("the line holds a line break or another control character: "
                         "pass one plain line")
    line = text.strip()
    if not line:
        raise ValueError("the line is empty")
    if len(line) > MAX_LINE:
        raise ValueError(f"the line has {len(line)} characters, the limit is {MAX_LINE}: "
                         "put the detail in the note the line is about")
    return line


def checked_time(value: str) -> str:
    """`value` as HH:MM, or ValueError when it is not one."""
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ValueError(f"the time must be HH:MM from 00:00 to 23:59: {value!r}")
    return value


def _refuse_conflict(target: Path) -> None:
    """Raise ValueError when a conflicted copy of `target` lies beside it.
    A person has to merge the two first, or the lines drift apart."""
    if not target.parent.is_dir():
        return
    for path in sorted(target.parent.iterdir()):
        if (path.name.startswith(target.stem)
                and _CONFLICT.match(path.name[len(target.stem):])):
            raise ValueError(f"a conflicted copy lies beside the note: {path}. "
                             "Merge it into the note and remove it first")


def _joined(text: str, entry: str) -> str:
    """What has to follow `text` so that `entry` is its last line: a blank
    line comes in between unless there is one or the entry continues a list."""
    lines = text.splitlines(keepends=True)
    nl = dn._newline_of(lines)
    gap = "" if lines[-1].endswith(("\n", "\r")) else nl
    if lines[-1].strip() and not lines[-1].startswith(("- ", "  ", "\t")):
        gap += nl
    return gap + entry + nl


def _compose(line: str, day: date | None, time: str | None = None) -> tuple[Path, str, str, str]:
    """The target, "created" or "appended", the text that is there, and the
    text to put after it."""
    if not dn.vault_root().is_dir():
        raise ValueError(f"`{dn.VAULT_KEY}` in `{sv.path()}` names no directory: {dn.vault_root()}")
    now = datetime.now()
    day = day or now.date()
    name = host()
    target = sn.log_dir() / f"Log {day.isoformat()} – {name}.md"
    _refuse_conflict(target)
    stamp = f"{now:%H:%M}" if time is None else time
    entry = f"- {stamp} {line}"
    there = target.exists()
    old = target.read_text(encoding="utf-8", newline="") if there else ""
    if old.strip():
        return target, "appended", old, _joined(old, entry)
    description = sn._quoted(f"Log of {name} on {day.isoformat()}.")
    return target, "appended" if there else "created", old, (
        f"---\ntype: log\ncreated: {day.isoformat()}\n"
        f"description: {description}\n---\n\n{entry}\n")


def _append(target: Path, text: str) -> None:
    """Add `text` to the end of `target` in one write. The note is never
    replaced: a line that an editor or a shell appended since it was read
    would go with the old file."""
    data = text.encode("utf-8")
    fd = os.open(target, os.O_WRONLY | os.O_APPEND)
    try:
        if os.write(fd, data) != len(data):
            raise OSError(f"only a part of the line was written to {target}")
    finally:
        os.close(fd)


def _create(target: Path, text: str) -> None:
    """Start `target` with `text`, whole or not at all. Raises FileExistsError
    when another program started the note in the meantime."""
    target.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the note and then linked to its name, because a link
    # never replaces a file. `.part` for the reason atomic_write names.
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(name, 0o644)
        os.link(name, target)
    finally:
        os.unlink(name)


def add(session: str, line: str, day: date | None = None,
        dry_run: bool = False, time: str | None = None) -> tuple[Path, str, str]:
    """Add `line` to the log of `day`, today by default, at `time` (HH:MM)
    when given.

    Holds the journal's lock, the one the other writers hold, so of two
    sessions that start the day's note at once the second adds to it. Raises
    ValueError or LookupError on input it will not write.
    """
    if sn.log_folder() is None:
        raise ValueError(f"`{sn.LOG_KEY}` is not set in `{sv.path()}`, so the skill writes "
                         "session notes: use session_note.py write")
    sn.check_session(session)
    line = checked_line(line)
    if time is not None:
        time = checked_time(time)
    if dry_run:
        target, what, old, new = _compose(line, day, time)
        return target, what, old + new
    with dn.lock_path().open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            target, what, old, new = _compose(line, day, time)
            if what == "created":
                try:
                    _create(target, new)
                    return target, what, new
                except FileExistsError:
                    target, what, old, new = _compose(line, day, time)
            _append(target, new)
            return target, what, old + new
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="log_note", description="Add one line to the day's log in <journal.log> of the vault.")
    subs = parser.add_subparsers(dest="command", required=True)
    cmd = subs.add_parser("add", help="add one line, and start the day's note when there is none")
    cmd.add_argument("--line", required=True,
                     help=f"one line of at most {MAX_LINE} characters, without the time")
    cmd.add_argument("--date", help="YYYY-MM-DD, default today")
    cmd.add_argument("--time", help="HH:MM for something that happened earlier, default now")
    cmd.add_argument("--dry-run", action="store_true", help="print the note instead of writing it")
    args = parser.parse_args(argv)

    # Ahead of every other check, as in session_note.py.
    if not sn.is_attended():
        print("log_note: not an attended session (CLAUDE_CODE_SESSION_ATTENDED is not 1 "
              "and this is not an interactive main Antigravity session); "
              "only an interactive main session writes a log line", file=sys.stderr)
        return 3
    try:
        day = date.fromisoformat(args.date) if args.date else None
        target, what, text = add(sn.default_session(), args.line, day, args.dry_run, args.time)
    except (OSError, ValueError, LookupError) as exc:
        print(f"log_note: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(f"would have {what} {target}\n\n{text}", end="")
    else:
        print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
