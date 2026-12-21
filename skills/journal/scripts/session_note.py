#!/usr/bin/env python3
"""Write a session note into `<vault.area>/sessions/` of the vault. Composes nothing.

    session_note.py write --title T --domain D [--domain D2] [--project HUB ...] --description S
        --body-file F [--session ID] [--date YYYY-MM-DD] [--dry-run]

The body is the model's own prose, already prose-checked, under `## `
headings taken from SECTIONS. This module names the file, writes the
frontmatter and the Day link (none with `journal.dailyNote` false), and on a later call from the same session
appends each section's text under its heading. `sessions.json` in the
journal's state root maps each session id to its note, so a session resumed
on another day extends the note it started instead of opening a second one.

With `journal.log` set, session notes are off: `write` refuses with exit 2,
and log_note.py adds a line to the log instead.

Exit 0 on a write, 2 on input it refuses, 3 outside an attended session. Only
an interactive main session writes a session note. Claude's
CLAUDE_CODE_SESSION_ATTENDED=1 marks one, and a headless `claude -p` run has
CLAUDE_CODE_SESSION_ATTENDED=0. Under Antigravity the session id is
ANTIGRAVITY_CONVERSATION_ID when CLAUDE_CODE_SESSION_ID is unset. A headless
`agy` run is refused whatever Claude's variables say. Otherwise Claude's
variables win when set; without them a run is attended when
ANTIGRAVITY_AGENT=1, it is not headless, and ANTIGRAVITY_CONVERSATION_ID
equals ANTIGRAVITY_ROOT_CONVERSATION_ID.

Stdlib only.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import sys
from datetime import date
from pathlib import Path, PurePosixPath

import antigravity_headless
import daily_note as dn
import journal_state as js
import skill_values as sv

# The ai-memory lint and hooks read every note in the AI area through the same
# reader, so the frontmatter an append extends is read the way they read it.
from frontmatter import parse_frontmatter

AREA_KEY = "vault.area"
DEFAULT_AREA = "AI"
DAILY_KEY = "journal.dailyNote"
LOG_KEY = "journal.log"

SECTIONS = ("Done", "Decisions", "Findings", "Memory candidates", "Next")

# Obsidian refuses * " \ / < > : | ? in a filename, and # ^ [ ] | mean
# something inside a wikilink, so a filename keeps none of them.
_UNSAFE = re.compile(r'[/\\:#^\[\]|?*"<>]')
# A session id goes into the frontmatter unquoted and keys the map.
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# A one-word domain goes into the flow list bare, the way Obsidian writes it.
_BARE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def default_session() -> str:
    """The session id from Claude's variable, else Antigravity's."""
    return (os.environ.get("CLAUDE_CODE_SESSION_ID")
            or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", ""))


def check_session(session: str) -> None:
    """Raise ValueError when `session` is not a session id."""
    if not session:
        raise ValueError("no session id: run where CLAUDE_CODE_SESSION_ID "
                         "or ANTIGRAVITY_CONVERSATION_ID is set")
    if not _SESSION.fullmatch(session):
        raise ValueError(f"{session!r} is not a session id")


def is_attended() -> bool:
    """Whether this is an interactive main session that may write a note.

    A headless Antigravity run is refused whatever Claude's variables say: an
    `agy -p` started from an attended Claude Code shell inherits its
    attendance marker and session id. Otherwise Claude's
    CLAUDE_CODE_SESSION_ATTENDED decides when its variable is set, and only
    exactly "1" attends. Without Claude's variables Antigravity attends when
    ANTIGRAVITY_AGENT=1, the run is not headless, and the conversation is the
    root one. A Claude session id without the attendance marker stays a
    refusal, because Claude's variables win when set.
    """
    if "CLAUDE_CODE_SESSION_ATTENDED" in os.environ:
        if os.environ["CLAUDE_CODE_SESSION_ATTENDED"] != "1":
            return False
        if os.environ.get("ANTIGRAVITY_AGENT") == "1":
            return not antigravity_headless.is_headless()
        return True
    if os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return False
    if os.environ.get("ANTIGRAVITY_AGENT") != "1":
        return False
    conversation = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    root = os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID", "")
    if not conversation or conversation != root:
        return False
    return not antigravity_headless.is_headless()


def safe_title(title: str) -> str:
    """`title` fit for a filename: each reserved character becomes a space and
    whitespace collapses. Umlauts and the en dash stay."""
    return " ".join(_UNSAFE.sub(" ", title).split())


class BadArea(ValueError, LookupError):
    """`vault.area` is not a relative path inside the vault. A LookupError
    too, so a hook or script reports it like a key that is not set."""


class BadDailyNote(ValueError, LookupError):
    """`journal.dailyNote` is set to something other than true or false."""


class BadLog(ValueError, LookupError):
    """`journal.log` is not a folder inside the vault."""


def _raw(key: str, values: dict | None):
    node = sv.load() if values is None else values
    for part in key.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


def _path_problem(node) -> str | None:
    """Why `node` is no path inside the vault, or None when it is one."""
    if not isinstance(node, str):
        return "must be a string"
    if "\\" in node:
        return "must not hold a backslash"
    if PurePosixPath(node.strip()).is_absolute():
        return "must be a relative path, not an absolute one"
    if ".." in PurePosixPath(node.strip()).parts:
        return "must not hold .."
    return None


def area(values: dict | None = None) -> PurePosixPath:
    """The folder of the notes inside the vault: `vault.area`, default `AI`.

    `""` and `.` mean the vault root. A trailing slash is dropped. An absolute
    path, `..` or a backslash raises BadArea naming the key. The same check
    and the same messages as ai-memory's notes.area(): the leaves share no
    code, so each holds its own copy."""
    node = _raw(AREA_KEY, values)
    if node is None:
        return PurePosixPath(DEFAULT_AREA)
    problem = _path_problem(node)
    if problem:
        raise BadArea(f"`{AREA_KEY}` in `{sv.path()}` {problem}: {node!r}. "
                      "Use a path inside the vault such as AI, or \"\" for the vault root")
    return PurePosixPath(node.strip())


def daily_note(values: dict | None = None) -> bool:
    """`journal.dailyNote`, true when not set. Raises BadDailyNote naming the
    key on a value that is not true or false."""
    node = _raw(DAILY_KEY, values)
    if node is None:
        return True
    if not isinstance(node, bool):
        raise BadDailyNote(f"`{DAILY_KEY}` in `{sv.path()}` must be true or false: {node!r}")
    return node


def log_set(values: dict | None = None) -> bool:
    """Whether `journal.log` holds anything, also a value log_folder()
    refuses. An empty string counts as not set."""
    node = _raw(LOG_KEY, values)
    return node is not None and not (isinstance(node, str) and not node.strip())


def log_folder(values: dict | None = None) -> PurePosixPath | None:
    """`journal.log`, the folder of the log inside the vault, or None when it
    is not set and the skill writes session notes. Checked like area(); the
    vault root is refused too, since every edit in the vault would then count
    as a log line. Raises BadLog naming the key."""
    if not log_set(values):
        return None
    node = _raw(LOG_KEY, values)
    problem = _path_problem(node)
    if problem is None and not PurePosixPath(node.strip()).parts:
        problem = "must name a folder below the vault root"
    if problem:
        raise BadLog(f"`{LOG_KEY}` in `{sv.path()}` {problem}: {node!r}. Use a folder "
                     "inside the vault such as Log, or leave the key out for session notes")
    return PurePosixPath(node.strip())


def sessions_dir() -> Path:
    return dn.vault_root() / area() / "sessions"


def log_dir() -> Path | None:
    """The folder of the log, or None while the skill writes session notes."""
    folder = log_folder()
    return None if folder is None else dn.vault_root() / folder


def note_path(d: date, title: str) -> Path:
    return sessions_dir() / f"{d:%Y-%m-%d} {safe_title(title)}.md"


def map_path() -> Path:
    """Next to the journal's lock, outside the vault: a session id is run
    state, and run state never syncs."""
    return js.state_root() / "sessions.json"


def _section_starts(lines: list[str], after: int = -1) -> list[int]:
    """The indexes of the `## ` lines past `after`, fenced code skipped.

    Through daily_note's one fence-aware scan, so a Markdown sample pasted
    into a section cannot split it.
    """
    starts = []
    at = dn._block_end(lines, after, ("## ",))
    while at < len(lines):
        starts.append(at)
        at = dn._block_end(lines, at, ("## ",))
    return starts


def _trimmed(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def parse_body(body: str) -> dict[str, list[str]]:
    """The body's lines per section, in SECTIONS order, empty sections left out.

    Raises ValueError on text before the first heading, on a `## ` heading
    that is not in SECTIONS and on a body with nothing under any heading.
    """
    lines = body.splitlines()
    starts = _section_starts(lines)
    if _trimmed(lines[:starts[0] if starts else len(lines)]):
        raise ValueError("text before the first section heading: the body starts "
                         f"with one of ## {', ## '.join(SECTIONS)}")
    found: dict[str, list[str]] = {}
    for at, end in zip(starts, [*starts[1:], len(lines)]):
        name = lines[at][3:].strip()
        if name not in SECTIONS:
            raise ValueError(f"unknown section {name!r}: the sections are {', '.join(SECTIONS)}")
        text = _trimmed(lines[at + 1:end])
        if text:
            found[name] = [*found[name], "", *text] if name in found else text
    if not found:
        raise ValueError("the body is empty: there is no text under any section")
    return {name: found[name] for name in SECTIONS if name in found}


def _quoted(text: str) -> str:
    """One line in YAML double quotes. JSON strings are valid YAML."""
    return json.dumps(" ".join(text.split()), ensure_ascii=False)


def _item(item: str) -> str:
    return item if _BARE.fullmatch(item) else json.dumps(item, ensure_ascii=False)


def _links(projects: list[str] | None) -> list[str]:
    """Hub names as wikilink items, deduplicated. Raises ValueError on a name
    a link cannot hold."""
    names = []
    for name in dict.fromkeys(" ".join(p.split()) for p in projects or []):
        if not name or _UNSAFE.search(name):
            raise ValueError(f"{name!r} is not a project hub name: it is empty or holds a "
                             "character a note name or a wikilink cannot hold")
        names.append(f"[[{name}]]")
    return names


def _block(key: str, items: list[str], nl: str, quote: bool = False) -> list[str]:
    """`key:` and one `  - item` row per item, Obsidian's own list form."""
    return [f"{key}:{nl}", *(f"  - {json.dumps(i, ensure_ascii=False) if quote else _item(i)}{nl}"
                             for i in items)]


def _new_note(session: str, title: str, domains: list[str], description: str,
              sections: dict[str, list[str]], d: date, day: str | None,
              projects: list[str] | None = None) -> str:
    """A new note. `day` names the daily note to link, None for no Day line.
    Keys in the vault's order: type, project, domain, updated, description."""
    links = _links(projects)
    head = ["type: session\n", *(_block("project", links, "\n", True) if links else []),
            *_block("domain", domains, "\n")]
    lines = ["---", *"".join(head).splitlines(),
             f"updated: {d.isoformat()}", f"description: {_quoted(description)}",
             f"generated: claude/{session}", "---", "",
             f"# {' '.join(title.split())}"]
    if day is not None:
        lines += ["", f"Day: [[{day}]]"]
    for name, text in sections.items():
        lines += ["", f"## {name}", "", *text]
    return "\n".join(lines) + "\n"


# The vault's frontmatter key order, for a key a note lacks.
KEY_ORDER = ("type", "status", "project", "domain", "progress", "updated",
             "created", "description", "tags", "aliases")


def _set_key(rows: list[str], key: str, value: str | list[str], nl: str,
             quote: bool = False) -> list[str]:
    """Frontmatter `rows` with the top-level `key` set to `value`.

    The old value can run over several lines, as `domain` does once Obsidian
    has rewritten the list in block form, and all of them go. Every other row
    stays as it was. A missing key is added ahead of the first present key
    that KEY_ORDER puts after it, else at the end. A list `value` is written as a block list.
    """
    new = ([f"{key}: {value}{nl}"] if isinstance(value, str)
           else _block(key, value, nl, quote))
    for i, row in enumerate(rows):
        if re.match(rf"{re.escape(key)}[ \t]*:(?=\s|$)", row):
            end = i + 1
            while end < len(rows) and (rows[end].startswith((" ", "\t", "- "))
                                       or rows[end].strip() == "-"):
                end += 1
            return [*rows[:i], *new, *rows[end:]]
    later = KEY_ORDER[KEY_ORDER.index(key) + 1:] if key in KEY_ORDER else ()
    at = next((i for i, row in enumerate(rows)
               if any(re.match(rf"{k}[ \t]*:(?=\s|$)", row) for k in later)), len(rows))
    return [*rows[:at], *new, *rows[at:]]


def _append(text: str, domains: list[str], description: str,
            sections: dict[str, list[str]], d: date, day: str | None,
            projects: list[str] | None = None) -> str:
    """`text` with `updated`, `domain` and `description` set, the day linked
    unless `day` is None, and each section's lines at the end of its own
    section.

    A section the note lacks goes in before the first heading that comes
    later in SECTIONS, else at the end. Lines outside those edits stay
    byte-identical, line endings included.
    """
    meta, _ = parse_frontmatter(text)
    lines = text.splitlines(keepends=True)
    nl = dn._newline_of(lines)
    close = next(i for i in range(1, len(lines)) if lines[i].rstrip() == "---")
    have = meta.get("domain")
    have = have if isinstance(have, list) else [have] if isinstance(have, str) and have else []
    rows = lines[1:close]
    rows = _set_key(rows, "updated", d.isoformat(), nl)
    rows = _set_key(rows, "domain", list(dict.fromkeys([*have, *domains])), nl)
    links = _links(projects)
    if links:
        old = meta.get("project")
        old = old if isinstance(old, list) else [old] if isinstance(old, str) and old else []
        rows = _set_key(rows, "project", list(dict.fromkeys([*old, *links])), nl, quote=True)
    rows = _set_key(rows, "description", _quoted(description), nl)
    lines = [lines[0], *rows, *lines[close:]]
    close = len(rows) + 1

    if day is not None:
        lines = _link_day(lines, close, day)

    for name, text_lines in sections.items():
        starts = _section_starts(lines, close)
        names: dict[str, int] = {}
        for i in starts:
            names.setdefault(lines[i][3:].strip(), i)
        if name in names:
            at = dn._block_end(lines, names[name], ("## ",))
            block = ["", *text_lines, ""]
        else:
            later = SECTIONS[SECTIONS.index(name) + 1:]
            at = next((i for i in starts if lines[i][3:].strip() in later), len(lines))
            block = ["", f"## {name}", "", *text_lines, ""]
        if at == len(lines):
            block = block[:-1]  # the note ends on its last line, not a blank one
        lines = dn._insert(lines, at, block)
    return "".join(lines)


def _link_day(lines: list[str], close: int, day: str) -> list[str]:
    """`lines` with the Day line linking `day`, the line added when absent."""
    link = f"[[{day}]]"
    starts = _section_starts(lines, close)
    head = range(close + 1, starts[0] if starts else len(lines))
    day_at = next((i for i in head if lines[i].startswith("Day:")), None)
    if day_at is None:
        title_at = next((i for i in head if lines[i].startswith("# ")), close)
        lines = dn._insert(lines, title_at + 1, ["", f"Day: {link}", ""])
    elif link not in lines[day_at]:
        row = lines[day_at]
        content = row.rstrip("\r\n")
        lines[day_at] = f"{content.rstrip()}, {link}{row[len(content):]}"
    return lines


def _read_map() -> dict:
    """The session map, {} before the first note. A map that does not read
    as a JSON object is refused, since overwriting it would drop every other
    session's entry."""
    path = map_path()
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a JSON object")
    return loaded


def _target(sessions: dict, session: str, d: date, title: str) -> Path:
    """The note the map names for this session while it is still a file in
    the sessions folder, else the note for this day and title."""
    rel = sessions.get(session)
    if isinstance(rel, str) and rel:
        mapped = dn.vault_root() / rel
        folder = sessions_dir().resolve()
        if mapped.is_file() and mapped.resolve().is_relative_to(folder):
            return mapped
    return note_path(d, title)


def _compose(sessions: dict, session: str, title: str, domains: list[str],
             description: str, sections: dict[str, list[str]], d: date,
             day: str | None, projects: list[str] | None = None) -> tuple[Path, str, str]:
    """The target, "created" or "appended", and the note's new text."""
    target = _target(sessions, session, d, title)
    if target.exists():
        old = target.read_text(encoding="utf-8", newline="")
        return target, "appended", _append(old, domains, description, sections, d, day, projects)
    return target, "created", _new_note(session, title, domains, description, sections, d, day, projects)


def _write(session: str, title: str, domains: list[str], description: str,
           body: str, d: date, dry_run: bool = False,
           projects: list[str] | None = None) -> tuple[Path, str, str]:
    if log_folder() is not None:
        raise ValueError(f"`{LOG_KEY}` is set in `{sv.path()}`, so session notes are off: "
                         "add a log line with log_note.py add")
    if not session:
        raise ValueError("no session id: pass --session, or run where CLAUDE_CODE_SESSION_ID "
                         "or ANTIGRAVITY_CONVERSATION_ID is set")
    check_session(session)
    if not safe_title(title):
        raise ValueError("the title is empty once the characters a filename cannot hold are gone")
    if not description.strip():
        raise ValueError("the description is empty")
    sections = parse_body(body)
    domains = list(dict.fromkeys(domains))
    _links(projects)
    # Both raise on a bad value before anything is written.
    area()
    linked = daily_note()
    if dry_run:
        # resolve_note names the daily note that ensure_note would create,
        # and creates nothing.
        return _compose(_read_map(), session, title, domains, description,
                        sections, d, dn.resolve_note(d).stem if linked else None, projects)
    with dn.lock_path().open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            sessions = _read_map()
            # Without the daily note, nothing here reads or creates one.
            day = dn.ensure_note(d)[0].stem if linked else None
            target, what, text = _compose(sessions, session, title, domains,
                                          description, sections, d, day, projects)
            target.parent.mkdir(parents=True, exist_ok=True)
            dn.atomic_write(target, text)
            sessions[session] = target.relative_to(dn.vault_root()).as_posix()
            dn.atomic_write(map_path(), json.dumps(
                sessions, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
            return target, what, text
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write(session: str, title: str, domains: list[str], description: str,
          body: str, d: date, projects: list[str] | None = None) -> Path:
    """Create the session's note, or append to it, and return its path.

    Holds the journal's lock, the one write_entry holds, across both
    read-modify-writes, the note's and the map's, so two sessions writing at
    once cannot drop each other's entry. The Day link names the daily note
    that ensure_note resolves, which creates it from the template when the
    day has none yet: a link check fails on a link that resolves to nothing.
    With `journal.dailyNote` false there is no Day link and no daily note.
    Raises ValueError on input it will not write.
    """
    return _write(session, title, domains, description, body, d, projects=projects)[0]


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="session_note", description="Write this session's note into <vault.area>/sessions/ of the vault.")
    subs = parser.add_subparsers(dest="command", required=True)
    cmd = subs.add_parser("write", help="create the session's note, or append to it")
    cmd.add_argument("--title", required=True)
    cmd.add_argument("--domain", action="append", required=True, help="once per domain")
    cmd.add_argument("--description", required=True, help="one line on what the session did")
    cmd.add_argument("--project", action="append", default=[],
                     help="name of an existing project hub, once per hub; written as a [[link]]")
    cmd.add_argument("--body-file", required=True,
                     help=f"the text under ## headings, each one of: {', '.join(SECTIONS)}")
    cmd.add_argument("--session", default=default_session(),
                     help="default: $CLAUDE_CODE_SESSION_ID, else $ANTIGRAVITY_CONVERSATION_ID")
    cmd.add_argument("--date", help="YYYY-MM-DD, default today")
    cmd.add_argument("--dry-run", action="store_true", help="print the note instead of writing it")
    args = parser.parse_args(argv)

    # Ahead of the body and of --dry-run, so an unattended run gets nothing.
    # Only argparse goes first, so that --help works anywhere.
    if not is_attended():
        print("session_note: not an attended session (CLAUDE_CODE_SESSION_ATTENDED is not 1 "
              "and this is not an interactive main Antigravity session); "
              "only an interactive main session writes a session note", file=sys.stderr)
        return 3
    try:
        when = date.fromisoformat(args.date) if args.date else date.today()
        body = Path(args.body_file).read_text(encoding="utf-8")
        target, what, text = _write(args.session, args.title, args.domain,
                                    args.description, body, when, args.dry_run, args.project)
    except (OSError, ValueError, LookupError) as exc:
        print(f"session_note: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(f"would have {what} {target}\n\n{text}", end="")
    else:
        print(f"{what} {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
