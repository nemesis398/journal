"""The Stop hooks of both harnesses while `journal.log` is set: what counts as
the log line, and what the reminder names."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures" / "antigravity"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(TESTS))
from subprocess_env import subprocess_env  # noqa: E402

VAULT = "/notes/my vault"
NOTE = f"{VAULT}/Log/Log 2026-10-17 – alpha.md"
WRITER = '"${CLAUDE_SKILL_DIR}/scripts/log_note.py"'

# A shell command that leaves a line in the log.
COUNTS = {
    "writer": f"python3 -B {WRITER} add --line 'x'",
    "writer after cd": "cd /x && timeout 20 python3 -B ~/s/log_note.py add --line x",
    "double quotes": f'echo "- 10:00 x" >> "{NOTE}"',
    "single quotes": f"printf '%s\\n' '- 10:00 x' >>'{NOTE}'",
    "escaped blanks": "echo x >> " + NOTE.replace(" ", "\\ "),
    "target first": f'>> "{NOTE}" echo x',
    "heredoc": f"cat >> \"{NOTE}\" <<'EOF'\n- 10:00 the day's line\nEOF",
    "heredoc first": f"cat <<'EOF' >> \"{NOTE}\"\n- 10:00 the day's line\nEOF",
    "after a heredoc": f"cat > /tmp/a <<EOF\nit's\nEOF\necho x >> \"{NOTE}\"",
    "variable": f'f="{NOTE}"\necho x >> "$f"',
    "variable in braces": f'V="{VAULT}"; echo x >> "${{V}}/Log/Log 2026-10-17 – alpha.md"',
    "substitution": f'echo x >> "{VAULT}/Log/Log $(date +%F) – $(hostname).md"',
    "after cd": f'cd "{VAULT}" && echo x >> "Log/Log 2026-10-17 – alpha.md"',
    "after two cds": f'cd "{VAULT}"; cd Log; echo x >> a.md',
    "relative": "echo x >> 'Log/Log 2026-10-17 – alpha.md'",
    "after a comment": f"# the day's line\necho x >> '{NOTE}'",
    "continued": f"echo x \\\n  >> '{NOTE}'",
    "writer continued": f"python3 -B {WRITER} \\\n  add --line x",
    "writer after a heredoc": f"cat > /tmp/a <<EOF\nit's\nEOF\npython3 -B {WRITER} add --line x",
    "writer after blank lines": f"\n\n  python3 -B {WRITER} add --line x",
    "writer in a substitution": f'out="$(python3 -B {WRITER} add --line x)"',
    "writer behind a nested quote": f'out="$(cd "$d" && python3 -B {WRITER} add --line x)"',
    "writer in backticks": f'out="`cd "$d"; python3 -B {WRITER} add --line x`"',
    "writer behind a quoted sign": f'A="a;b" python3 -B {WRITER} add --line x',
    "heredoc with a continued line": f"cat <<'EOF' \\\n  >> '{NOTE}'\n- 10:00 the day's line\nEOF",
    "writer behind a continued heredoc": f"cat <<EOF \\\n && python3 -B {WRITER} add --line x\nit's\nEOF",
    "writer after a quoted opener": f"grep '<<EOF' x\npython3 -B {WRITER} add --line \"$(cat <<EOF\nx\nEOF\n)\"",
    "writer after an opener in a comment": f"# fill <<EOF\npython3 -B {WRITER} add --line x\nEOF",
    "writer after a shift": f"n=$((1<<x))\npython3 -B {WRITER} add --line x\nx",
    "writer behind an open quote": f"echo it's\npython3 -B {WRITER} add --line x",
    "the line from a heredoc": f"python3 -B {WRITER} add --line \"$(cat <<'EOF'\nthe day's line\nEOF\n)\"",
}
# One that does not.
MISSES = {
    "help": f"python3 -B {WRITER} --help",
    "grep for the writer": 'grep -n "log_note.py add" SKILL.md',
    "the other writer": "python3 -B ~/s/session_note.py write --title T",
    "writer in a heredoc": f"cat > /tmp/a <<'EOF'\npython3 -B {WRITER} add --line x\nEOF",
    "writer in the second heredoc": f"cat <<A - <<B\nA\npython3 -B {WRITER} add --line x\nB",
    "writer in a message": "git commit -m 'docs: say how\n\npython3 -B ~/s/log_note.py add --line x'",
    "writer in an escaped heredoc": f"cat <<\\EOF\npython3 -B {WRITER} add --line x\nEOF",
    "writer in a heredoc with tabs": f"cat <<-EOF\n\tpython3 -B {WRITER} add --line x\n\tEOF",
    "writer for another shell": "bash -c 'cd /x && python3 -B ~/s/log_note.py add --line x'",
    "writer in a text after an escape": "echo \\; 'say\npython3 -B ~/s/log_note.py add --line x'",
    "writer in a comment": f"ls # or; python3 -B {WRITER} add --line x",
    "read": f'cat "{NOTE}"',
    "grep for the sign": f"grep '>>' \"{NOTE}\"",
    "quoted command": f"echo 'run: echo x >> {VAULT.replace(' ', '')}/Log/a.md'",
    "in a heredoc": f"cat > /tmp/a <<EOF\necho x >> '{NOTE}'\nEOF",
    "in a comment": f"ls # echo x >> '{NOTE}'",
    "another folder": f'echo x >> "{VAULT}/Logbook/a.md"',
    "out of the folder": f'echo x >> "{VAULT}/Log/../a.md"',
    "relative elsewhere": f"cd /x && echo x >> 'Log/a.md'",
}


class Cases:
    """What holds in both harnesses. A subclass says how each one drives."""

    CONFIG = {"vault": {"root": VAULT}, "journal": {"languageRule": "English.", "log": "Log"}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.config = self.tmp / "config.json"
        self.configure(self.CONFIG)
        self.count = 0

    def configure(self, values: dict) -> None:
        self.config.write_text(json.dumps(values), encoding="utf-8")

    def env(self) -> dict:
        return subprocess_env(JOURNAL_CONFIG=str(self.config),
                              JOURNAL_STATE_ROOT=str(self.tmp / "state"),
                              PYTHONDONTWRITEBYTECODE="1")

    def after(self, *turn) -> str | None:
        """The reminder of a session that worked, took `turn` and went quiet."""
        self.count += 1
        path = self.tmp / f"t{self.count}.jsonl"
        steps = [*self.edit("/x/y.py"), *(turn[0] if turn else []), *self.quiet(), *self.quiet()]
        path.write_text("".join(json.dumps(step) + "\n" for step in steps), encoding="utf-8")
        done = self.drive(str(path), f"s{self.count}")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return self.reminder(done.stdout)

    def test_the_reminder_names_the_log_line(self):
        reminder = self.after()
        self.assertIn("log line", reminder)
        self.assertIn("journal skill", reminder)
        self.assertNotIn("session note", reminder)

    def test_a_command_that_leaves_a_line_counts(self):
        for name, command in COUNTS.items():
            with self.subTest(name):
                self.assertIsNone(self.after(self.shell(command, cwd=VAULT)))

    def test_a_command_that_leaves_none_does_not_count(self):
        for name, command in MISSES.items():
            with self.subTest(name):
                self.assertIsNotNone(self.after(self.shell(command, cwd=VAULT)))

    def test_a_long_command_is_read_in_no_time(self):
        # Each of these took time by the square of its length.
        for name, command in {"blank lines": "\n" * 60_000,
                              "shifts": "cout << a << b;\n" * 12_000,
                              "assignments": "A=1\n" * 40_000,
                              "ends": "x=1;y=2;" * 20_000,
                              "openers": "cat <<A <<B\nA\n" * 12_000}.items():
            with self.subTest(name):
                start = time.monotonic()
                self.assertIsNotNone(self.after(self.shell(command, cwd=VAULT)))
                self.assertLess(time.monotonic() - start, 5)

    def test_an_edit_counts_under_the_log_folder_alone(self):
        self.assertIsNone(self.after(self.edit(NOTE)))
        self.assertIsNotNone(self.after(self.edit(f"{VAULT}/AI/sessions/2026-10-17 X.md")))

    def test_without_the_key_the_log_does_not_count(self):
        self.configure({"vault": {"root": VAULT},
                        "journal": {"languageRule": "English.", "dailyNote": False}})
        for turn in (self.edit(NOTE), self.shell(COUNTS["writer"], cwd=VAULT),
                     self.shell(COUNTS["double quotes"], cwd=VAULT)):
            self.assertIn("session note", self.after(turn))


class Claude(Cases, unittest.TestCase):
    def turn(self, block: dict, cwd: str) -> list[dict]:
        return [{"type": "user", "entrypoint": "cli", "cwd": cwd,
                 "message": {"role": "user", "content": "go on"}},
                {"type": "assistant", "entrypoint": "cli", "cwd": cwd,
                 "message": {"role": "assistant", "content": [block]}}]

    def quiet(self):
        return self.turn({"type": "text", "text": "Because."}, "/elsewhere")

    def edit(self, path):
        return self.turn({"type": "tool_use", "name": "Edit",
                          "input": {"file_path": path}}, "/elsewhere")

    def shell(self, command, cwd):
        return self.turn({"type": "tool_use", "name": "Bash",
                          "input": {"command": command}}, cwd)

    def drive(self, transcript, session):
        payload = {"cwd": str(self.tmp), "session_id": session, "transcript_path": transcript}
        return subprocess.run(
            [sys.executable, "-B", str(ROOT / "adapters" / "claude" / "stop.py")],
            input=json.dumps(payload), capture_output=True, text=True, env=self.env(), timeout=60)

    def reminder(self, stdout):
        return json.loads(stdout)["hookSpecificOutput"]["additionalContext"] if stdout else None


class Antigravity(Cases, unittest.TestCase):
    def turn(self, call: dict | None) -> list[dict]:
        return [{"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "go on"},
                {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "done",
                 "tool_calls": [call] if call else []}]

    def quiet(self):
        return self.turn(None)

    def edit(self, path):
        return self.turn({"name": "edit_file", "args": {"Path": path}})

    def shell(self, command, cwd):
        return self.turn({"name": "run_command", "args": {"CommandLine": command, "Cwd": cwd}})

    def drive(self, transcript, session):
        payload = json.loads((FIXTURES / "Stop.json").read_text(encoding="utf-8"))
        payload.update(cwd=str(self.tmp), conversationId=session, transcriptPath=transcript)
        driver = ("import os, sys\n"
                  f"sys.path.insert(0, {str(ROOT / 'adapters' / 'antigravity')!r})\n"
                  "import _common, stop\n"
                  "table = {os.getpid(): (0, ['python3']), os.getppid(): (0, ['bash'])}\n"
                  "_common.run(lambda data: stop.handle(data, table=table))\n")
        return subprocess.run([sys.executable, "-B", "-c", driver], input=json.dumps(payload),
                              capture_output=True, text=True, env=self.env(), timeout=60)

    def reminder(self, stdout):
        return json.loads(stdout).get("reason")


if __name__ == "__main__":
    unittest.main()
