"""The Antigravity Stop adapter: Antigravity's input, transcript and replies."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures" / "antigravity"
ADAPTER = ROOT / "adapters" / "antigravity" / "stop.py"
FIXTURE_TRANSCRIPT = FIXTURES / "transcript.jsonl"

sys.path.insert(0, str(TESTS))
from subprocess_env import subprocess_env  # noqa: E402

NUDGE = ("This session changed files and has not written a session note. "
         "If any of it clears the bar in the journal skill, a decision whose "
         "reasoning will matter later, a non-obvious finding, or a finished "
         "artifact, write the session note now with that skill. If none of it "
         "does, say so in one line and carry on.")
STOP_CONFIG = {"vault": {"root": "/notes/vault"},
               "journal": {"protectedSection": "## Logbook",
                           "languageRule": "English."}}
SESSION_NOTE = "/notes/vault/AI/sessions/2026-10-17 Stop hooks.md"
WRITER = "~/.claude/skills/journal/scripts/session_note.py"

PARENT = 2
AGY = 3
INIT = 4
INTERACTIVE_TABLE = {PARENT: (INIT, ["/bin/bash"]),
                     INIT: (0, ["/sbin/init"])}
HEADLESS_TABLE = {PARENT: (AGY, ["/bin/bash"]),
                  AGY: (INIT, ["/usr/bin/agy", "--print"]),
                  INIT: (0, ["/sbin/init"])}


def user_step(text="do it"):
    return {"source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
            "created_at": "2026-12-17T12:00:00Z",
            "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n"
                       "<ADDITIONAL_METADATA>\n{}\n</ADDITIONAL_METADATA>"}


def model_step(tool_calls=None, content="done"):
    record = {"source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
              "created_at": "2026-12-17T12:00:01Z",
              "model": "gemini-4-neon-high", "input_tokens": 100,
              "cache_read_tokens": 0, "output_tokens": 8}
    if tool_calls is not None:
        record["tool_calls"] = tool_calls
    if content is not None:
        record["content"] = content
    return record


def edit_turn(path="/home/user/project/app.py"):
    return [user_step(), model_step([{
        "name": "edit_file",
        "args": {"Path": path, "Target": "hello", "Replacement": "hi"}}])]


def quiet_turn():
    return [user_step("why?"), model_step(content="Because.")]


def injected_step(source="SYSTEM"):
    """A USER_INPUT step that is not the user's own."""
    return {"source": source, "type": "USER_INPUT", "status": "DONE",
            "created_at": "2026-12-17T12:00:00Z",
            "content": "<USER_REQUEST>\ninjected\n</USER_REQUEST>"}


def tool_turn(name, **args):
    return [user_step("write it up"),
            model_step([{"name": name, "args": args}], content=None)]


class StopCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_root = Path(self.tmp.name) / "state"
        self.previous = {name: os.environ.get(name)
                         for name in ("JOURNAL_STATE_ROOT", "JOURNAL_CONFIG",
                                      "JOURNAL_VAULT")}
        os.environ["JOURNAL_STATE_ROOT"] = str(self.state_root)
        self.config = Path(self.tmp.name) / "config.json"
        self.config.write_text(json.dumps(STOP_CONFIG), encoding="utf-8")
        os.environ["JOURNAL_CONFIG"] = str(self.config)
        os.environ.pop("JOURNAL_VAULT", None)
        self.addCleanup(self._restore)

    def _restore(self):
        for name, value in self.previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def transcript(self, *groups, name="transcript.jsonl"):
        path = Path(self.tmp.name) / name
        records = [record for group in groups for record in group]
        numbered = []
        for index, record in enumerate(records):
            record = dict(record)
            record["step_index"] = index
            numbered.append(record)
        path.write_text("\n".join(json.dumps(r) for r in numbered) + "\n",
                        encoding="utf-8")
        return str(path)

    def payload(self, transcript, **extra):
        base = json.loads((FIXTURES / "Stop.json").read_text(encoding="utf-8"))
        base["cwd"] = self.tmp.name
        base["workspacePaths"] = [self.tmp.name]
        base["conversationId"] = "conversation-1"
        base["transcriptPath"] = str(transcript) if transcript is not None else None
        base.update(extra)
        return base

    def drive_with_table(self, payload, table, **env):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        driver = (
            "import os, sys\n"
            f"sys.path.insert(0, {str(ADAPTER.parent)!r})\n"
            "import _common, stop\n"
            "table = {os.getpid(): (2, ['python3'])}\n"
            f"table.update({table!r})\n"
            "def handler(data):\n"
            "    return stop.handle(data, table=table)\n"
            "_common.run(handler)\n"
        )
        return subprocess.run(
            [sys.executable, "-B", "-c", driver],
            input=text, capture_output=True, text=True,
            env=subprocess_env(JOURNAL_CONFIG=str(self.config),
                               JOURNAL_STATE_ROOT=str(self.state_root), **env))

    def drive(self, payload, **env):
        return self.drive_with_table(payload, INTERACTIVE_TABLE, **env)

    def assertEmpty(self, done):
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "{}\n")

    def assertContinues(self, done):
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.count("\n"), 1, done.stdout)
        self.assertEqual(json.loads(done.stdout),
                         {"decision": "continue", "reason": NUDGE})


class TestFires(StopCase):
    def test_the_stop_fixture_with_a_noteworthy_transcript_continues(self):
        done = self.drive(self.payload(FIXTURE_TRANSCRIPT))
        self.assertContinues(done)
        self.assertEqual(done.stderr, "")

    def test_only_once_per_conversation(self):
        payload = self.payload(FIXTURE_TRANSCRIPT)
        self.assertContinues(self.drive(payload))
        self.assertEmpty(self.drive(payload))
        other = dict(payload, conversationId="conversation-2")
        self.assertContinues(self.drive(other))

    def test_fully_idle_false_stands_down_without_consuming_the_nudge(self):
        payload = self.payload(FIXTURE_TRANSCRIPT, fullyIdle=False)
        self.assertEmpty(self.drive(payload))
        self.assertContinues(self.drive(self.payload(FIXTURE_TRANSCRIPT)))

    def test_not_while_a_continuation_is_active(self):
        payload = self.payload(FIXTURE_TRANSCRIPT, continuationActive=True)
        self.assertEmpty(self.drive(payload))
        self.assertContinues(self.drive(self.payload(FIXTURE_TRANSCRIPT)))

    def test_an_unmodified_session_is_not_nudged(self):
        path = self.transcript(quiet_turn(), quiet_turn(), quiet_turn())
        self.assertEmpty(self.drive(self.payload(path)))

    def test_not_while_work_is_still_running(self):
        for name, path in (
                ("one-turn", self.transcript(edit_turn())),
                ("two-turns", self.transcript(edit_turn(), quiet_turn()))):
            with self.subTest(name=name):
                self.assertEmpty(self.drive(self.payload(path)))

    def test_a_write_under_the_sessions_folder_counts_as_journalled(self):
        cases = (
            ("write_file", "write_file", {"Path": SESSION_NOTE, "Content": "# T"}),
            ("replace", "replace_file_content",
             {"TargetFile": SESSION_NOTE, "Target": "a", "Replacement": "b"}),
            ("edit", "edit_file",
             {"Path": SESSION_NOTE, "Target": "a", "Replacement": "b"}),
        )
        for name, tool, args in cases:
            with self.subTest(name=name):
                path = self.transcript(
                    edit_turn(), tool_turn(tool, **args),
                    quiet_turn(), quiet_turn(), name=f"{name}.jsonl")
                self.assertEmpty(self.drive(self.payload(
                    path, conversationId=f"conversation-{name}")))

    def test_the_writer_command_counts_as_journalled(self):
        path = self.transcript(
            edit_turn(),
            tool_turn("run_command",
                      CommandLine=f"python3 -B {WRITER} write --title T "
                                  "--domain ai --description D --body-file /tmp/body.md"),
            quiet_turn(), quiet_turn())
        self.assertEmpty(self.drive(self.payload(path)))

    def test_mentions_of_the_writer_do_not_count(self):
        path = self.transcript(
            edit_turn(), tool_turn("run_command", CommandLine=f"cat {WRITER}"),
            quiet_turn(), quiet_turn())
        self.assertContinues(self.drive(self.payload(path)))

    def test_a_git_commit_counts_as_a_change(self):
        path = self.transcript(
            tool_turn("run_command", CommandLine="git commit -m x"),
            quiet_turn(), quiet_turn())
        self.assertContinues(self.drive(self.payload(path)))

    def test_the_configured_commit_command_counts_as_a_change(self):
        values = json.loads(json.dumps(STOP_CONFIG))
        values["vault"]["commit"] = "notes-commit"
        self.config.write_text(json.dumps(values), encoding="utf-8")
        path = self.transcript(
            tool_turn("run_command", CommandLine="notes-commit 'docs: note' notes/x.md"),
            quiet_turn(), quiet_turn())
        self.assertContinues(self.drive(self.payload(path)))

    def test_a_missing_transcript_stands_down(self):
        self.assertEmpty(self.drive(self.payload(None)))

    def test_only_the_users_own_steps_open_a_turn(self):
        # A USER_INPUT step whose source is not USER_EXPLICIT does not open a
        # turn: after one quiet turn it must not hide the edit still in the
        # trailing two turns.
        for source in ("SYSTEM", "USER_IMPLICIT", None):
            with self.subTest(source=source):
                path = self.transcript(
                    edit_turn(), quiet_turn(), [injected_step(source)],
                    name=f"injected-{source}.jsonl")
                self.assertEmpty(self.drive(self.payload(path)))

    def test_an_injected_step_between_turns_does_not_break_the_count(self):
        path = self.transcript(
            edit_turn(), [injected_step()], quiet_turn(), quiet_turn())
        self.assertContinues(self.drive(self.payload(path)))


class TestHeadlessAndSubagent(StopCase):
    def standdown_reason(self):
        records = list(self.state_root.rglob("standdown.json"))
        self.assertEqual(len(records), 1)
        return json.loads(records[0].read_text(encoding="utf-8"))["reason"]

    def stamps(self):
        return [p for p in self.state_root.rglob("*.json")
                if p.name != "standdown.json"]

    def test_a_headless_run_is_not_nudged(self):
        payload = self.payload(FIXTURE_TRANSCRIPT)
        self.assertEmpty(self.drive_with_table(payload, HEADLESS_TABLE))
        self.assertEqual(self.standdown_reason(), "headless")
        self.assertEqual(self.stamps(), [])

    def test_a_subagent_is_not_nudged(self):
        payload = self.payload(FIXTURE_TRANSCRIPT,
                               rootConversationId="conversation-root",
                               conversationId="conversation-child")
        self.assertEmpty(self.drive_with_table(payload, INTERACTIVE_TABLE))
        self.assertEqual(self.standdown_reason(), "subagent")
        self.assertEqual(self.stamps(), [])

    def test_a_main_conversation_with_matching_root_is_nudged(self):
        payload = self.payload(FIXTURE_TRANSCRIPT,
                               rootConversationId="conversation-1")
        self.assertContinues(self.drive_with_table(payload, INTERACTIVE_TABLE))

    def test_headless_and_subagent_stand_down_before_config_and_stamp(self):
        self.config.unlink()
        cases = (
            ("headless", self.payload(FIXTURE_TRANSCRIPT), HEADLESS_TABLE),
            ("subagent", self.payload(FIXTURE_TRANSCRIPT,
                                      rootConversationId="conversation-root",
                                      conversationId="conversation-child"),
             INTERACTIVE_TABLE),
        )
        for reason, payload, table in cases:
            with self.subTest(reason=reason):
                if self.state_root.exists():
                    shutil.rmtree(self.state_root)
                done = self.drive_with_table(payload, table)
                self.assertEmpty(done)
                self.assertEqual(done.stderr, "")
                self.assertEqual(self.standdown_reason(), reason)
                self.assertEqual(self.stamps(), [])


class TestConfig(StopCase):
    def test_a_missing_config_is_silent_and_names_the_file_once(self):
        self.config.unlink()
        payload = self.payload(FIXTURE_TRANSCRIPT)
        first = self.drive(payload)
        self.assertEqual((first.returncode, first.stdout), (0, "{}\n"))
        lines = first.stderr.splitlines()
        self.assertEqual(len(lines), 1, first.stderr)
        self.assertIn(str(self.config), lines[0])
        self.assertIn("vault.root", lines[0])
        again = self.drive(payload)
        self.assertEqual((again.returncode, again.stdout, again.stderr),
                         (0, "{}\n", ""))
        other = self.drive(dict(payload, conversationId="conversation-2"))
        self.assertEqual(len(other.stderr.splitlines()), 1, other.stderr)

    def test_any_stop_key_missing_silences_it(self):
        for key in ("vault.root", "journal.protectedSection", "journal.languageRule"):
            with self.subTest(key=key):
                values = json.loads(json.dumps(STOP_CONFIG))
                head, tail = key.split(".")
                del values[head][tail]
                self.config.write_text(json.dumps(values), encoding="utf-8")
                done = self.drive(self.payload(
                    FIXTURE_TRANSCRIPT, conversationId=f"conversation-{key}"))
                self.assertEqual((done.returncode, done.stdout), (0, "{}\n"))
                lines = done.stderr.splitlines()
                self.assertEqual(len(lines), 1, done.stderr)
                self.assertIn(key, lines[0])
                self.assertIn(str(self.config), lines[0])

    def test_a_malformed_config_silences_it(self):
        self.config.write_text('{"vault": {"root": ', encoding="utf-8")
        done = self.drive(self.payload(FIXTURE_TRANSCRIPT))
        self.assertEqual((done.returncode, done.stdout), (0, "{}\n"))
        self.assertIn(str(self.config), done.stderr)

    def test_journal_vault_stands_in_for_the_vault_root(self):
        values = json.loads(json.dumps(STOP_CONFIG))
        del values["vault"]["root"]
        self.config.write_text(json.dumps(values), encoding="utf-8")
        done = self.drive(self.payload(FIXTURE_TRANSCRIPT),
                          JOURNAL_VAULT=self.tmp.name)
        self.assertContinues(done)

    def test_daily_off_needs_no_protected_section(self):
        values = json.loads(json.dumps(STOP_CONFIG))
        del values["journal"]["protectedSection"]
        values["journal"]["dailyNote"] = False
        self.config.write_text(json.dumps(values), encoding="utf-8")
        done = self.drive(self.payload(FIXTURE_TRANSCRIPT))
        self.assertContinues(done)


class TestFailOpen(StopCase):
    def test_garbage_stdin_returns_an_empty_object(self):
        done = self.drive("not json at all")
        self.assertEmpty(done)
        self.assertNotIn("Traceback", done.stdout)
        self.assertNotIn("Traceback", done.stderr)

    def test_empty_stdin_returns_an_empty_object(self):
        self.assertEmpty(self.drive(""))

    def test_non_object_payloads_return_an_empty_object(self):
        for raw in ("[]", "null", '"x"'):
            with self.subTest(raw=raw):
                done = self.drive(raw)
                self.assertEmpty(done)
                self.assertNotIn("Traceback", done.stdout)

    def test_the_kill_switch_is_silent(self):
        done = self.drive(self.payload(FIXTURE_TRANSCRIPT), disabled=True)
        self.assertEmpty(done)
        standdowns = list(self.state_root.rglob("standdown.json"))
        self.assertTrue(standdowns)
        record = json.loads(standdowns[0].read_text(encoding="utf-8"))
        self.assertEqual(record["reason"], "disabled")

    def test_a_claude_payload_stands_down(self):
        # Route R keeps Claude's hooks file pointing at the Claude adapter;
        # a Claude-shaped Stop input must not nudge through this one either.
        payload = {"hook_event_name": "Stop", "session_id": "s1",
                   "cwd": self.tmp.name, "transcript_path": str(FIXTURE_TRANSCRIPT)}
        self.assertEmpty(self.drive(payload))

    def test_an_exception_in_the_handler_prints_no_traceback(self):
        driver = (
            "import sys\n"
            f"sys.path.insert(0, {str(ADAPTER.parent)!r})\n"
            "import _common\n"
            "def boom(payload):\n"
            "    raise RuntimeError('boom')\n"
            "_common.run(boom)\n"
        )
        done = subprocess.run(
            [sys.executable, "-B", "-c", driver],
            input='{"hookEventName": "Stop"}', capture_output=True, text=True,
            env=subprocess_env(JOURNAL_STATE_ROOT=str(self.state_root)))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "{}\n")
        self.assertNotIn("Traceback", done.stdout)
        self.assertNotIn("Traceback", done.stderr)
        log = self.state_root / "journal.log"
        self.assertIn("RuntimeError: boom", log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
