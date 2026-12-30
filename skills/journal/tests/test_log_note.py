"""log_note.py, the writer of the log that `journal.log` turns on."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
import log_note  # noqa: E402
from frontmatter import parse_frontmatter  # noqa: E402
from subprocess_env import subprocess_env  # noqa: E402

DAY = "2026-10-17"
HOST = socket.gethostname().split(".")[0].lower()
LINE = "[[Plan]]: step 2 ticked. Source: the test run."


class LogCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.state = self.tmp / "state"
        self.config_file = self.tmp / "config.json"
        self.config(log="Notes/Log")
        self.note = self.vault / "Notes" / "Log" / f"Log {DAY} – {HOST}.md"

    def config(self, **journal) -> None:
        self.config_file.write_text(json.dumps({
            "vault": {"root": str(self.vault)},
            "journal": {"languageRule": "English.", **journal}}), encoding="utf-8")

    def env(self, attended: str | None = "1", session: str | None = "session-1") -> dict:
        env = subprocess_env(JOURNAL_STATE_ROOT=str(self.state),
                             JOURNAL_CONFIG=str(self.config_file),
                             PYTHONDONTWRITEBYTECODE="1")
        for name, value in (("CLAUDE_CODE_SESSION_ATTENDED", attended),
                            ("CLAUDE_CODE_SESSION_ID", session)):
            env.pop(name, None)
            if value is not None:
                env[name] = value
        return env

    def run_script(self, script: str, *args: str, **env) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *args],
                              capture_output=True, text=True, encoding="utf-8",
                              env=self.env(**env), timeout=60)

    def add(self, line: str = LINE, *extra: str, **env) -> subprocess.CompletedProcess:
        return self.run_script("log_note.py", "add", "--line", line, "--date", DAY,
                               *extra, **env)

    def existing(self, text: str) -> None:
        self.note.parent.mkdir(parents=True, exist_ok=True)
        self.note.write_text(text, encoding="utf-8", newline="")

    def text(self) -> str:
        return self.note.read_bytes().decode("utf-8")

    def assertRefused(self, done, code: int = 2, *names: str) -> None:
        self.assertEqual(done.returncode, code, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertTrue(done.stderr.startswith("log_note: "), done.stderr)
        for name in names:
            self.assertIn(name, done.stderr)


class Add(LogCase):
    def test_a_new_note_has_the_frontmatter_and_the_line(self):
        done = self.add()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout, f"{self.note}\n")
        self.assertRegex(self.text(), re.compile(
            rf'\A---\ntype: log\ncreated: {DAY}\ndescription: "[^"\n]+"\n---\n\n'
            rf"- ([01]\d|2[0-3]):[0-5]\d {re.escape(LINE)}\n\Z"))
        meta, _ = parse_frontmatter(self.text())
        self.assertEqual(meta["type"], "log")
        # The run state stays out of the vault.
        self.assertEqual([p for p in self.vault.rglob("*") if p.is_file()], [self.note])

    def test_a_second_line_goes_below_the_first(self):
        self.add("first")
        head = self.text()
        self.assertEqual(self.add("second").returncode, 0)
        self.assertRegex(self.text(), rf"\A{re.escape(head)}- \d\d:\d\d second\n\Z")

    def test_the_note_that_is_there_stays_as_it_was(self):
        for old, joined in (
                ("---\ntype: log\n---\n\n- 09:00 a", "\n"),
                ("---\ntype: log\n---\n\n- 09:00 a\n  more\n", ""),
                ("---\r\ntype: log\r\n---\r\n\r\n- 09:00 a\r\n", ""),
                ("---\ntype: log\n---\n", "\n"),
                ("---\ntype: log\n---\n\n", ""),
                ("---\ntype: log\n---\n\nA paragraph.\n", "\n")):
            with self.subTest(old=old):
                self.existing(old)
                self.assertEqual(self.add("b").returncode, 0)
                nl = "\r\n" if "\r\n" in old else "\n"
                self.assertRegex(self.text(),
                                 rf"\A{re.escape(old + joined)}- \d\d:\d\d b{nl}\Z")

    def test_a_note_that_is_there_is_appended_to_and_never_replaced(self):
        # A line that another program appends in the meantime would be lost in
        # a replaced note, and a note that is a symlink would turn into a file.
        old = "---\ntype: log\n---\n\n- 09:00 a\n\n"
        real = self.tmp / "real.md"
        real.write_text(old, encoding="utf-8")
        self.note.parent.mkdir(parents=True)
        self.note.symlink_to(real)
        inode = real.stat().st_ino
        self.assertEqual(self.add("b").returncode, 0)
        self.assertTrue(self.note.is_symlink())
        self.assertEqual(real.stat().st_ino, inode)
        self.assertRegex(self.text(), rf"\A{re.escape(old)}- \d\d:\d\d b\n\Z")

    def test_an_empty_note_gets_the_frontmatter(self):
        for old in ("", "\n"):
            with self.subTest(old=old):
                self.existing(old)
                self.assertEqual(self.add().returncode, 0)
                self.assertRegex(self.text(), r"\A\n?---\ntype: log\n")
                self.assertIn(LINE, self.text())

    def test_a_note_that_another_program_starts_in_the_meantime_keeps_its_line(self):
        create = log_note._create

        def late(target, text):
            self.existing("- 09:00 a\n")
            create(target, text)

        with mock.patch.dict(os.environ, self.env(), clear=True), \
                mock.patch.object(log_note, "_create", late):
            _, what, _ = log_note.add("session-1", "b", date.fromisoformat(DAY))
        self.assertEqual(what, "appended")
        self.assertRegex(self.text(), r"\A- 09:00 a\n- \d\d:\d\d b\n\Z")
        self.assertEqual(list(self.note.parent.iterdir()), [self.note])

    def test_the_date_defaults_to_today(self):
        before = date.today()
        done = self.run_script("log_note.py", "add", "--line", LINE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(done.stdout.rstrip("\n"), {
            str(self.note.with_name(f"Log {d.isoformat()} – {HOST}.md"))
            for d in (before, date.today())})

    def test_a_dry_run_writes_nothing(self):
        done = self.add(LINE, "--dry-run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(str(self.note), done.stdout)
        self.assertIn(LINE, done.stdout)
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertFalse(self.state.exists())

    def test_a_given_time_stands_in_front_of_the_line(self):
        done = self.add(LINE, "--time", "09:05")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout, f"{self.note}\n")
        self.assertEqual(self.text().splitlines()[-1], f"- 09:05 {LINE}")

    def test_an_earlier_time_follows_a_later_line(self):
        old = "---\ntype: log\n---\n\n- 14:00 a\n"
        self.existing(old)
        self.assertEqual(self.add("b", "--time", "08:00").returncode, 0)
        self.assertEqual(self.text(), old + "- 08:00 b\n")

    def test_the_time_boundaries_are_accepted(self):
        for given in ("00:00", "23:59"):
            with self.subTest(given=given):
                self.note.unlink(missing_ok=True)
                done = self.add(LINE, "--time", given)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                self.assertEqual(self.text().splitlines()[-1], f"- {given} {LINE}")

    def test_a_dry_run_with_a_time_writes_nothing(self):
        done = self.add(LINE, "--time", "09:05", "--dry-run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        self.assertIn(f"- 09:05 {LINE}", done.stdout)
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertFalse(self.state.exists())

    def test_without_a_time_the_time_of_the_write_is_used(self):
        before = datetime.now().strftime("%H:%M")
        done = self.add()
        after = datetime.now().strftime("%H:%M")
        self.assertEqual(done.returncode, 0, done.stderr)
        line = self.text().splitlines()[-1]
        self.assertIn(line.split(" ")[1], {before, after})

    def test_two_sessions_at_once_lose_no_line(self):
        runs = [subprocess.Popen(
            [sys.executable, "-B", str(SCRIPTS / "log_note.py"), "add", "--line",
             f"line {n}", "--date", DAY], env=self.env(), stdout=subprocess.DEVNULL)
            for n in range(12)]
        self.assertEqual([run.wait(timeout=60) for run in runs], [0] * 12)
        found = re.findall(r"line (\d+)$", self.text(), re.M)
        self.assertEqual(sorted(map(int, found)), list(range(12)))


class Refuses(LogCase):
    def test_a_line_that_is_not_one_plain_line(self):
        for line in ("", "   ", "a\nb", "a\n", "a\rb", "a\tb", "a\x1bb", "a\x85b",
                     "a\u2028b", "x" * 501):
            with self.subTest(line=line[:10]):
                self.assertRefused(self.add(line))
                self.assertEqual(list(self.vault.iterdir()), [])

    def test_500_characters_are_the_limit(self):
        self.assertEqual(self.add("ü" * 500).returncode, 0)

    def test_a_bad_time(self):
        bad = ("9:05", "24:00", "12:60", "1205", "12:05:00", " 12:05", "12:05\n",
               "\u0661\u0662:\u0660\u0665", "")
        for given in bad:
            for extra in ((), ("--dry-run",)):
                with self.subTest(given=given, extra=extra):
                    self.assertRefused(self.add(LINE, "--time", given, *extra))
                    self.assertEqual(list(self.vault.iterdir()), [])

    def test_an_unattended_run_with_a_bad_time_exits_3(self):
        self.assertRefused(self.add(LINE, "--time", "9:05", attended=None), 3, "attended")
        self.assertFalse(self.state.exists())

    def test_a_bad_date(self):
        self.assertRefused(self.run_script("log_note.py", "add", "--line", LINE,
                                           "--date", "17.10.2026"))

    def test_a_vault_that_is_not_there(self):
        self.vault.rmdir()
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                self.assertRefused(self.add(LINE, *extra), 2, "vault.root", str(self.vault))
                self.assertFalse(self.vault.exists())

    def test_a_note_with_a_conflicted_copy_beside_it(self):
        stem = self.note.stem
        for name in (f"{stem} (conflicted copy 2026-10-17 101500).md",
                     f"{stem} (Alice's conflicted copy 2026-10-17).md",
                     f"{stem}.sync-conflict-20261017-101500-ABCDEFG.md",
                     f"{stem}_conflict-20261017-101500.md"):
            for old in ("- 09:00 a\n", None):
                with self.subTest(name=name, old=old):
                    self.note.unlink(missing_ok=True)
                    self.existing("- 09:00 a\n")
                    if old is None:
                        self.note.unlink()
                    copy = self.note.with_name(name)
                    copy.write_text("- 09:00 b\n", encoding="utf-8")
                    self.assertRefused(self.add(), 2, name)
                    self.assertRefused(self.add(LINE, "--dry-run"), 2, name)
                    copy.unlink()
                    if old is not None:
                        self.assertEqual(self.text(), old)

    def test_the_conflicted_copy_of_another_note_does_not_matter(self):
        self.existing("- 09:00 a\n")
        for name in (f"Log 2026-10-16 – {HOST} (conflicted copy 2026-10-16 101500).md",
                     f"Log {DAY} – {HOST}2 (conflicted copy 2026-10-17 101500).md"):
            self.note.with_name(name).write_text("x\n", encoding="utf-8")
        self.assertEqual(self.add().returncode, 0)

    def test_an_unattended_run_exits_3(self):
        for attended in (None, "0", ""):
            for extra in ((), ("--dry-run",)):
                with self.subTest(attended=attended, extra=extra):
                    self.assertRefused(self.add(LINE, *extra, attended=attended), 3, "attended")
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_a_run_without_a_session_exits_2(self):
        for session in (None, "", "../x"):
            with self.subTest(session=session):
                self.assertRefused(self.add(session=session), 2, "session id")

    def test_without_the_key_it_names_the_other_writer(self):
        self.config()
        self.assertRefused(self.add(), 2, "journal.log", "session_note.py")

    def test_a_bad_folder_names_the_key(self):
        self.config(log="../Log")
        self.assertRefused(self.add(), 2, "journal.log", str(self.config_file))


class SessionNote(LogCase):
    """session_note.py write while the log is on."""

    def write(self, *extra: str) -> subprocess.CompletedProcess:
        body = self.tmp / "body.md"
        body.write_text("## Done\n\nX.\n", encoding="utf-8")
        return self.run_script("session_note.py", "write", "--title", "T", "--domain", "d",
                               "--description", "D", "--body-file", str(body), *extra)

    def test_it_refuses_and_names_the_log_writer(self):
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                done = self.write(*extra)
                self.assertEqual((done.returncode, done.stdout), (2, ""))
                self.assertIn("log_note.py", done.stderr)
                self.assertEqual(list(self.vault.iterdir()), [])

    def test_a_bad_folder_is_refused_too(self):
        self.config(log="/abs", dailyNote=False)
        done = self.write()
        self.assertEqual(done.returncode, 2)
        self.assertIn("journal.log", done.stderr)


if __name__ == "__main__":
    unittest.main()
