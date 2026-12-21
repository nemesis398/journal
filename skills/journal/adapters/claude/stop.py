#!/usr/bin/env python3
# adapters/claude/stop.py
"""Stop hook: remind the session to journal, once, when work has wound down."""
from __future__ import annotations

import os
import sys

import _common
import session_note
import skill_values as sv
from _common import js

# The tuning knob of this design. At 2 the nudge can arrive a turn later than
# ideal; at 1 it can interrupt a turn where the model only answered a
# question. Once-per-session bounds the damage either way. Revisit after a
# week of real sessions.
QUIET_TURNS = 2

NUDGE = ("This session changed files and has not written a session note. "
         "If any of it clears the bar in the journal skill, a decision whose "
         "reasoning will matter later, a non-obvious finding, or a finished "
         "artifact, write the session note now with that skill. If none of it "
         "does, say so in one line and carry on.")


def handle(payload: dict) -> dict | None:
    cwd = payload.get("cwd")

    transcript = payload.get("transcript_path")
    if not transcript:
        js.record_standdown(cwd, "stop", "no_transcript")
        return None

    # Ahead of every check below, because nothing they decide matters to a
    # headless run: only an interactive main session writes a session note,
    # and a nudge costs a `claude -p` run a turn with nobody there to read it.
    if not _common.is_interactive(_common._tail_records(transcript)):
        js.record_standdown(cwd, "stop", "not_interactive")
        return None

    # A previous Stop hook is why the session is still running: an autonomous
    # /goal loop, an agent, a skill. Injecting into that is how a run gets
    # steered off its own condition. The stamp stays untouched so the nudge
    # can still fire once the loop actually ends.
    if payload.get("stop_hook_active"):
        js.record_standdown(cwd, "stop", "stop_hook_active")
        return None

    if _common.goal_is_active(transcript):
        js.record_standdown(cwd, "stop", "goal_active")
        return None

    session = payload.get("session_id", "")
    stamp = js.read_stamp(cwd, session)

    # The skill it points at stops without any of its Stop keys, the
    # protected section only while the daily note is on, and on a refused
    # `vault.area`, `journal.log` or `journal.dailyNote`, so a reminder would only send the
    # session into that stop. JOURNAL_VAULT stands in for `vault.root`, as
    # it does in daily_note.vault_root(). One
    # line says why, on stderr, which Claude Code keeps out of the session,
    # and only once per session: the stamp remembers it was said.
    unset = [key for key in sv.needed()
             if not (key == "vault.root" and os.environ.get("JOURNAL_VAULT"))]
    if unset:
        js.record_standdown(cwd, "stop", "no_config")
        if not stamp.get("warned"):
            keys = ", ".join(f"`{key}`" for key in unset)
            print(f"journal: the Stop reminder is off: set or fix {keys} in `{sv.path()}`",
                  file=sys.stderr)
            stamp["warned"] = True
            js.write_stamp(cwd, session, stamp)
        return None

    if stamp.get("fired"):
        return None

    # Past the gate, so `vault.root` (or JOURNAL_VAULT), `vault.area` and
    # `journal.log` are known good, and the folder is where the writer puts
    # the log while `journal.log` is set, else the session notes.
    log = session_note.log_dir()
    folder = (log or session_note.sessions_dir()).resolve()
    seen = _common.turns(transcript, commit=sv.get("vault.commit"),
                         sessions=folder, log_mode=log is not None, cwd=cwd)
    if any(turn["journalled"] for turn in seen):
        js.record_standdown(cwd, "stop", "already_journalled")
        return None
    if not any(turn["modified"] for turn in seen):
        return None
    if len(seen) < QUIET_TURNS:
        return None
    if any(turn["modified"] for turn in seen[-QUIET_TURNS:]):
        js.record_standdown(cwd, "stop", "still_working")
        return None

    stamp["fired"] = True
    js.write_stamp(cwd, session, stamp)
    return _common.emit("Stop", _common.LOG_NUDGE if log else NUDGE)


if __name__ == "__main__":
    _common.run(handle)
