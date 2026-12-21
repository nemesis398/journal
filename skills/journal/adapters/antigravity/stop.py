#!/usr/bin/env python3
# adapters/antigravity/stop.py
"""Stop hook for Antigravity: remind the session to journal, once, when work has wound down."""
from __future__ import annotations

import os
import sys

import _common
import antigravity_headless
import session_note
import skill_values as sv
from _common import js

QUIET_TURNS = 2

NUDGE = ("This session changed files and has not written a session note. "
         "If any of it clears the bar in the journal skill, a decision whose "
         "reasoning will matter later, a non-obvious finding, or a finished "
         "artifact, write the session note now with that skill. If none of it "
         "does, say so in one line and carry on.")


def handle(payload: dict, table=None) -> dict | None:
    cwd = payload.get("cwd")

    # A headless run never gets a reminder, and neither does a subagent,
    # whose conversation differs from the root one. Both stand down before
    # a stamp is read or written.
    if antigravity_headless.is_headless(table=table):
        js.record_standdown(cwd, "stop", "headless")
        return None
    root = payload.get("rootConversationId")
    if root is not None and payload.get("conversationId") != root:
        js.record_standdown(cwd, "stop", "subagent")
        return None

    transcript = payload.get("transcriptPath")
    if not transcript:
        js.record_standdown(cwd, "stop", "no_transcript")
        return None

    # A previous Stop hook is why the session is still running, so leave the
    # stamp untouched and check again when it ends. The field is Antigravity's
    # continuationActive; a missing or non-boolean value counts as false.
    if payload.get("continuationActive") is True:
        js.record_standdown(cwd, "stop", "stop_hook_active")
        return None

    # Antigravity also fires Stop while background work continues; nudge only
    # when the session is fully idle.
    if payload.get("fullyIdle") is not True:
        js.record_standdown(cwd, "stop", "not_idle")
        return None

    session = payload.get("conversationId", "")
    stamp = js.read_stamp(cwd, session)

    # The skill it points at stops without any of its Stop keys, the
    # protected section only while the daily note is on, and on a refused
    # `vault.area`, `journal.log` or `journal.dailyNote`, so a reminder would only send the
    # session into that stop. JOURNAL_VAULT stands in for `vault.root`. One
    # line says why, on stderr, and only once per conversation: the stamp
    # remembers it was said.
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
    return {"decision": "continue", "reason": _common.LOG_NUDGE if log else NUDGE}


if __name__ == "__main__":
    _common.run(handle)
