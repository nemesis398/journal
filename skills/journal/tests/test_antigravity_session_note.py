"""The session note writer under Antigravity: conversation id and attendance."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import session_note as sn  # noqa: E402

BODY = "## Done\n\nWrote it.\n"
D = "2026-10-17"
TITLE = "Under agy"
NOTE = "2026-10-17 Under agy.md"


class AttendedCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.state = self.tmp / "state"
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps({
            "vault": {"root": str(self.vault)},
            "journal": {"dailyNote": False,
                        "protectedSection": "## Logbook",
                        "languageRule": "English."},
        }), encoding="utf-8")
        self.body = self.tmp / "body.md"
        self.body.write_text(BODY, encoding="utf-8")
        self.base_env = {
            "JOURNAL_VAULT": str(self.vault),
            "JOURNAL_STATE_ROOT": str(self.state),
            "JOURNAL_CONFIG": str(self.config),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }

    def run_main(self, env, headless=False, extra=()):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {**self.base_env, **env}, clear=True), \
                mock.patch.object(sn.antigravity_headless, "is_headless",
                                  return_value=headless) as check, \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = sn.main(["write", "--title", TITLE, "--domain", "claude-code",
                            "--description", "D.", "--body-file", str(self.body),
                            "--date", D, *extra])
        return code, out.getvalue(), err.getvalue(), check

    def map_keys(self):
        return sorted(json.loads((self.state / "sessions.json").read_text(encoding="utf-8")))

    def text(self):
        return (self.vault / "AI" / "sessions" / NOTE).read_text(encoding="utf-8")

    def assertWroteNothing(self):
        self.assertEqual(list(self.vault.rglob("*")), [])
        self.assertFalse(self.state.exists())


class Matrix(AttendedCase):
    def test_claude_attended_writes(self):
        code, out, err, check = self.run_main({
            "CLAUDE_CODE_SESSION_ATTENDED": "1",
            "CLAUDE_CODE_SESSION_ID": "claude-1"})
        self.assertEqual((code, err), (0, ""))
        self.assertIn("created", out)
        self.assertEqual(self.map_keys(), ["claude-1"])
        self.assertIn("generated: claude/claude-1\n", self.text())
        self.assertEqual(check.call_count, 0)

    def test_claude_attended_without_agy_never_walks_processes(self):
        code, out, err, check = self.run_main({
            "CLAUDE_CODE_SESSION_ATTENDED": "1",
            "CLAUDE_CODE_SESSION_ID": "claude-1"}, headless=True)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("created", out)
        self.assertEqual(self.map_keys(), ["claude-1"])
        self.assertEqual(check.call_count, 0)

    def test_claude_attended_with_agy_headless_is_refused(self):
        # An `agy -p` started from an attended Claude Code shell inherits its
        # attendance marker and session id; the headless agy run must win.
        code, out, err, check = self.run_main({
            "CLAUDE_CODE_SESSION_ATTENDED": "1",
            "CLAUDE_CODE_SESSION_ID": "claude-1",
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID": "conv-main",
        }, headless=True)
        self.assertEqual(code, 3, err)
        self.assertEqual(out, "")
        self.assertIn("attended", err)
        self.assertEqual(check.call_count, 1)
        self.assertWroteNothing()

    def test_claude_zero_with_agy_variables_stays_refused(self):
        for value in ("0", "", "true", " 1"):
            with self.subTest(attended=value):
                code, out, err, check = self.run_main({
                    "CLAUDE_CODE_SESSION_ATTENDED": value,
                    "CLAUDE_CODE_SESSION_ID": "claude-1",
                    "ANTIGRAVITY_AGENT": "1",
                    "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
                    "ANTIGRAVITY_ROOT_CONVERSATION_ID": "conv-main",
                }, headless=False)
                self.assertEqual(code, 3, err)
                self.assertEqual(out, "")
                self.assertIn("attended", err)
                self.assertEqual(check.call_count, 0)
                self.assertWroteNothing()

    def test_agy_main_is_attended_and_takes_the_conversation_id(self):
        code, out, err, check = self.run_main({
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID": "conv-main",
        }, headless=False)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("created", out)
        self.assertEqual(self.map_keys(), ["conv-main"])
        self.assertIn("generated: claude/conv-main\n", self.text())
        self.assertEqual(check.call_count, 1)

    def test_agy_subagent_is_refused(self):
        code, out, err, check = self.run_main({
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-child",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID": "conv-root",
        }, headless=False)
        self.assertEqual(code, 3, err)
        self.assertEqual(out, "")
        self.assertIn("attended", err)
        self.assertWroteNothing()

    def test_agy_headless_is_refused(self):
        code, out, err, check = self.run_main({
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID": "conv-main",
        }, headless=True)
        self.assertEqual(code, 3, err)
        self.assertEqual(out, "")
        self.assertIn("attended", err)
        self.assertEqual(check.call_count, 1)
        self.assertWroteNothing()

    def test_neither_harness_is_refused_without_a_process_walk(self):
        code, out, err, check = self.run_main({}, headless=False)
        self.assertEqual(code, 3, err)
        self.assertEqual(out, "")
        self.assertIn("attended", err)
        self.assertEqual(check.call_count, 0)
        self.assertWroteNothing()

    def test_agy_agent_needs_the_root_conversation(self):
        code, out, err, check = self.run_main({
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
        })
        self.assertEqual(code, 3, err)
        self.assertWroteNothing()

    def test_claude_session_without_attendance_marker_is_refused(self):
        code, out, err, check = self.run_main({
            "CLAUDE_CODE_SESSION_ID": "claude-1",
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
            "ANTIGRAVITY_ROOT_CONVERSATION_ID": "conv-main",
        })
        self.assertEqual(code, 3, err)
        self.assertWroteNothing()


class SessionId(AttendedCase):
    def test_claude_session_id_wins_over_the_conversation_id(self):
        code, out, err, check = self.run_main({
            "CLAUDE_CODE_SESSION_ATTENDED": "1",
            "CLAUDE_CODE_SESSION_ID": "claude-1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
        })
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.map_keys(), ["claude-1"])

    def test_the_conversation_id_is_the_fallback_when_claude_s_id_is_unset(self):
        code, out, err, check = self.run_main({
            "CLAUDE_CODE_SESSION_ATTENDED": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-main",
        })
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.map_keys(), ["conv-main"])
        self.assertIn("generated: claude/conv-main\n", self.text())


if __name__ == "__main__":
    unittest.main()
