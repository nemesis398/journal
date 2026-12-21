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
from bisect import bisect_left
from pathlib import Path

import journal_state as js

TAIL_BYTES = 262_144

# What counts as journalled: the writer run with its verb, or an edit to a file
# under the folder it writes to, which the Stop hook hands to turns() resolved.
# That is session_note.py and the sessions folder, or, while `journal.log` is
# set, log_note.py and the log folder, where a shell append counts too. The
# command has to stand where a command starts, at the beginning or after `&&`,
# `;`, `|`, a parenthesis or a newline, with the verb right after the script.
# Anything looser counts a session that greps for the command, prints the
# script or asks it for --help, which is what a session working on this skill
# does all day.
#
# The interpreter may be named by a path, and the script by a quoted one, as
# a plugin's SKILL.md writes it from ${CLAUDE_SKILL_DIR}; a quoted path may
# hold a space. In front of it may stand environment assignments (`A=1`),
# `env` and `timeout N`, in any order and number.
def _writer_run(script: str, verb: str) -> re.Pattern:
    return re.compile(
        r"(?:^|[;&|(\n])[^\S\n]*(?:(?:\w+=[^\s;&|]*|env|timeout[^\S\n]+\d\S*)[^\S\n]+)*"
        r"(?:[^\s;&|]*python3?(?:\s+-\S+)*\s+)?"
        rf"(?:\"[^\"\n]*|'[^'\n]*|[^\s;&|]*){script}\.py[\"']?\s+{verb}\b")


SESSION_NOTE_WRITE = _writer_run("session_note", "write")
LOG_NOTE_ADD = _writer_run("log_note", "add")

# The reminder while `journal.log` is set, the same in both harnesses.
LOG_NUDGE = ("This session changed files and has not added a log line. "
             "If any of it is a change worth finding again, add the log line now "
             "with the journal skill, one line per change. If none of it is, "
             "or the line is there already, say so in one line and carry on.")

# Just enough shell to find what `>>` appends to: a comment, a word with its
# quotes, the append itself, and the signs that end a command.
_TOKEN = re.compile(r"""(?P<comment>(?<![^\s;&|()])\#[^\n]*)
    | (?P<word>(?:"(?:\\.|[^"\\])*" | '[^']*' | \\. | [^\s;&|()<>"'\\])+)
    | (?P<append>>>)
    | (?P<end>[;&|()\n])""", re.S | re.X)
_PIECE = re.compile(r""""((?:\\.|[^"\\])*)"|'([^']*)'|\\(.)|([^"'\\]+)""", re.S)
_VARIABLE = re.compile(r"\$(?:(\w+)|\{(\w+)\})")
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(.*)", re.S)
# Words after which a command still starts.
_LEADS = {"export", "then", "do", "else", "{", "!"}

# The text in a command that the patterns above must not read. The handoff
# plugin's advisor holds the same, because a plugin installs alone.
_IN_CODE = re.compile(r"""\\.|'[^']*'|"|\$\(\(|[()`\n]|\#|<<<|<<""", re.S)
_IN_QUOTE = re.compile(r"""\\.|"|\$\(\(|\$\(|`|[;&|(\n]""", re.S)
_HEREDOC_END = re.compile(r"""(-?)[ \t]*(?:\\?([\w.+-]+)|'([^'\n]+)'|"([^"\n]+)")""")
_PAREN = re.compile(r"[()]")
_NOT_NEWLINE = re.compile(r"[^\n]")


def _quiet(text: str) -> str:
    """`text` in quotes, without the signs after which a command starts."""
    return re.sub(r"[;&|(]", "_", text).replace("\n", " ")


def _heredoc_lines(command: str) -> dict[tuple[bool, str], list[tuple[int, int]]]:
    """Where each line stands, by whether tabs lead it and what follows them."""
    lines: dict[tuple[bool, str], list[tuple[int, int]]] = {}
    at = 0
    for line in command.split("\n"):
        bare = line.lstrip("\t")
        lines.setdefault((bare != line, bare), []).append((at, at + len(line)))
        at += len(line) + 1
    return lines


def _read_shell(command: str, quotes: bool) -> str:
    """`command` with blanks for the text of each heredoc and, with `quotes`,
    without what only looks like a command in quotes and comments.

    Follows quotes, substitutions and continued lines as the shell does, and
    each character keeps its place. A heredoc without its end stays, and so do
    quotes that do not close.
    """
    out = list(command)
    lines = None
    stack = ["("]  # what is open: a "(" or a "`" holds code, a '"' text
    heredocs: list[tuple[str, bool]] = []  # opened on this line
    at = 0
    while found := (_IN_QUOTE if stack[-1] == '"' else _IN_CODE).search(command, at):
        start, at = found.span()
        sign = found[0]
        if sign == "$((":
            depth = 2
            while depth and (paren := _PAREN.search(command, at)):
                depth += 1 if paren[0] == "(" else -1
                at = paren.end()
        elif sign == "`":
            if stack[-1] == "`":
                stack.pop()
            else:
                stack.append("`")
        elif stack[-1] == '"':
            if sign == '"':
                stack.pop()
            elif sign == "$(":
                stack.append("(")
            elif quotes:
                out[start:at] = _quiet(sign)
        elif sign == '"' or sign == "(":
            stack.append(sign)
        elif sign == ")":
            if len(stack) > 1 and stack[-1] == "(":
                stack.pop()
        elif sign[0] == "'" or sign[0] == "\\":
            if quotes:
                out[start:at] = "  " if sign == "\\\n" else _quiet(sign)
        elif sign == "#":
            if start == 0 or command[start - 1] in " \t\n;&|()":
                end = command.find("\n", start)
                at = len(command) if end < 0 else end
                if quotes:
                    out[start:at] = " " * (at - start)
        elif sign == "<<":
            if end := _HEREDOC_END.match(command, at):
                heredocs.append((end[2] or end[3] or end[4], bool(end[1])))
                at = end.end()
        elif sign == "\n" and heredocs:
            if lines is None:
                lines = _heredoc_lines(command)
            text = at
            for word, tabs in heredocs:
                ends = [places[i] for key in ((False, word), (True, word))[:1 + tabs]
                        if (places := lines.get(key))
                        and (i := bisect_left(places, (text, 0))) < len(places)]
                if ends:
                    at = min(ends)[1]
                    out[text:at] = _NOT_NEWLINE.sub(" ", command[text:at])
                    text = at + 1
            heredocs = []
    if quotes and ('"' in stack or "`" in stack):
        return _read_shell(command, False)
    return "".join(out)


def without_heredocs(command: str) -> str:
    """`command` with blanks for the text and the end of each heredoc."""
    return _read_shell(command, False)


def commands_of(command: str) -> str:
    """`command` without the text that only looks like a command: in a
    heredoc, in a comment, in quotes. What a quoted substitution runs stays."""
    return _read_shell(command, True)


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


def _word_value(word: str, names: dict) -> str:
    """`word` without its quotes, each variable `names` holds put in. Anything
    else the shell would expand stays as it is written."""
    def expand(text: str) -> str:
        return _VARIABLE.sub(
            lambda m: names.get(m[1] or m[2], m[0]), text)

    out = []
    for double, single, escaped, bare in _PIECE.findall(word):
        if double:
            out.append(re.sub(r"\\([\"\\$`])", r"\1", expand(double)))
        else:
            out.append(single or escaped or expand(bare))
    return "".join(out)


def appended_files(command: str, cwd: str | None) -> list[str]:
    """The files `command` appends to with `>>`, as absolute paths where the
    command and `cwd`, the folder it starts in, tell.

    Follows `cd`, and variables set in the command itself. Not a shell: a
    target that only running the command would tell comes back as written.
    """
    command = without_heredocs(command).replace("\\\n", "")
    names = dict(os.environ)
    here = cwd or ""
    found = []
    starts, target, cd = True, False, False
    for token in _TOKEN.finditer(command):
        kind = token.lastgroup
        if kind == "append":
            target = True
        elif kind == "end":
            starts, target, cd = True, False, False
        elif kind == "word":
            if target:
                path = os.path.expanduser(_word_value(token[0], names))
                found.append(os.path.join(here, path))
                target = False
            elif cd:
                here = os.path.join(here, os.path.expanduser(_word_value(token[0], names)))
                cd = False
            elif starts:
                assigned = _ASSIGNMENT.fullmatch(token[0])
                if assigned:
                    names[assigned[1]] = _word_value(assigned[2], names)
                elif token[0] not in _LEADS:
                    starts, cd = False, token[0] == "cd"
    return found


def command_journals(command: str, folder: Path | None, log: bool,
                     cwd: str | None) -> bool:
    """Whether a shell command writes the session note or, with `log`, a log
    line: log_note.py add, or an append to a file under `folder`."""
    if not log:
        return bool(SESSION_NOTE_WRITE.search(commands_of(command)))
    return bool(LOG_NOTE_ADD.search(commands_of(command))) or any(
        os.path.isabs(path) and _under(path, folder)
        for path in appended_files(command, cwd))


def commit_pattern(command: str | None) -> re.Pattern | None:
    """What a run of the vault's commit command looks like, or None.

    `command` is `vault.commit`, run as `COMMAND MESSAGE PATH...`; it changes
    files as `git commit` does. Matched where a command starts and followed
    by a blank, so a session that greps for it or runs a longer name does
    not count. Search it in commands_of().
    """
    if not command or not command.strip():
        return None
    return re.compile(r"(?:^|[;&|(\n])[^\S\n]*" + re.escape(command.strip()) + r"\s")
