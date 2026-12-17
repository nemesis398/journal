"""The shared Antigravity headless check, driven with fake process tables."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import antigravity_headless as ah  # noqa: E402

SELF = 100


def table(agy_argv=None, *, parent=40):
    """A process chain from SELF up to init. `agy_argv` makes `parent` an
    `agy` process; without it the chain has no `agy` ancestor at all."""
    entries = {
        SELF: (90, ["python3", "-B", "stop.py"]),
        90: (parent, ["/bin/bash"]),
        parent: (1, [*agy_argv] if agy_argv is not None else ["/usr/bin/login"]),
        1: (0, ["/sbin/init"]),
    }
    return entries


class Flags(unittest.TestCase):
    def test_each_headless_flag_form_is_headless(self):
        for args in (
                ["-p"],
                ["--print"],
                ["--prompt"],
                ["--print=hello"],
                ["--prompt=hello"],
                ["--model", "flash", "-p", "hello"],
                ["run", "--print=hello"]):
            with self.subTest(args=args):
                argv = ["/usr/bin/agy", *args]
                self.assertTrue(ah.is_headless(pid=SELF, table=table(argv)))

    def test_interactive_flags_are_not_headless(self):
        for args in (
                [],
                ["-i"],
                ["--prompt-interactive"],
                ["--prompt-interactive=hi"],
                ["--prompt-interactive", "hi"],
                ["--model", "flash"]):
            with self.subTest(args=args):
                argv = ["/usr/bin/agy", *args]
                self.assertFalse(ah.is_headless(pid=SELF, table=table(argv)))

    def test_only_the_exact_flag_forms_count(self):
        for args in (["-pfoo"], ["--printer"], ["--prompting"],
                     ["--print-interactive"], ["--prompt-interactive=hi"]):
            with self.subTest(args=args):
                argv = ["/usr/bin/agy", *args]
                self.assertFalse(ah.is_headless(pid=SELF, table=table(argv)))

    def test_the_agy_program_is_matched_by_its_basename(self):
        self.assertTrue(ah.is_headless(
            pid=SELF, table=table(["/opt/bin/agy", "-p"])))
        self.assertFalse(ah.is_headless(
            pid=SELF, table=table(["/usr/bin/agy-wrapper", "-p"])))


class Ancestors(unittest.TestCase):
    def test_no_agy_ancestor_is_interactive(self):
        self.assertFalse(ah.is_headless(pid=SELF, table=table(None)))

    def test_the_nearest_agy_ancestor_decides(self):
        inner_interactive = {
            SELF: (90, ["python3"]),
            90: (80, ["/bin/bash"]),
            80: (70, ["/usr/bin/agy", "-i"]),
            70: (1, ["/usr/bin/agy", "-p"]),
            1: (0, ["/sbin/init"]),
        }
        self.assertFalse(ah.is_headless(pid=SELF, table=inner_interactive))
        inner_headless = {
            SELF: (90, ["python3"]),
            90: (80, ["/bin/bash"]),
            80: (70, ["/usr/bin/agy", "--print"]),
            70: (1, ["/usr/bin/agy", "--prompt-interactive"]),
            1: (0, ["/sbin/init"]),
        }
        self.assertTrue(ah.is_headless(pid=SELF, table=inner_headless))

    def test_an_unreadable_chain_counts_as_headless(self):
        cases = {
            "missing ancestor": {SELF: (90, ["python3"])},
            "unreadable self": {SELF: None},
            "malformed entry": {SELF: "broken"},
            "malformed ppid": {SELF: ("90", ["python3"])},
            "cycle": {SELF: (90, ["python3"]), 90: (SELF, ["/bin/bash"])},
        }
        for name, entries in cases.items():
            with self.subTest(name=name):
                self.assertTrue(ah.is_headless(pid=SELF, table=entries))

    def test_an_unreadable_parent_past_the_nearest_agy_does_not_matter(self):
        entries = {SELF: (90, ["python3"]),
                   90: (80, ["/bin/bash"]),
                   80: (1, ["/usr/bin/agy", "-p"])}
        self.assertTrue(ah.is_headless(pid=SELF, table=entries))
        entries[80] = (1, ["/usr/bin/agy", "-i"])
        self.assertFalse(ah.is_headless(pid=SELF, table=entries))


class Readers(unittest.TestCase):
    def test_proc_reader_returns_the_parent_and_argument_vector(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_dir = Path(tmp) / "123"
            pid_dir.mkdir()
            (pid_dir / "cmdline").write_bytes(b"/usr/bin/agy\0--print\0hello\0")
            (pid_dir / "status").write_text(
                "Name:\tagy\nState:\tS (sleeping)\nPPid:\t45\n", encoding="utf-8")
            self.assertEqual(ah._read_proc(123, root=tmp),
                             (45, ["/usr/bin/agy", "--print", "hello"]))
            (pid_dir / "status").write_text("Name:\tagy\n", encoding="utf-8")
            self.assertIsNone(ah._read_proc(123, root=tmp))

    def test_proc_reader_returns_none_for_a_missing_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(ah._read_proc(123, root=tmp))

    def test_ps_reader_returns_the_parent_and_argument_vector(self):
        done = subprocess.CompletedProcess(
            ["ps"], 0, stdout="  45 agy /usr/bin/agy --prompt hello\n", stderr="")
        self.assertEqual(ah._read_ps(123, run=lambda *a, **k: done),
                         (45, ["agy", "--prompt", "hello"]))

    def test_ps_reader_keeps_the_program_name_when_the_path_has_a_space(self):
        for flags, expected in (("--print hello", True),
                                ("--prompt-interactive hi", False)):
            with self.subTest(flags=flags):
                done = subprocess.CompletedProcess(
                    ["ps"], 0,
                    stdout=f"  45 agy /opt/my tools/agy {flags}\n", stderr="")
                info = ah._read_ps(123, run=lambda *a, **k: done)
                self.assertIsNotNone(info)
                self.assertEqual(info[0], 45)
                self.assertEqual(ah.headless_argv(info[1]), expected)

    def test_ps_with_a_space_in_the_path_still_finds_the_agy_ancestor(self):
        done = subprocess.CompletedProcess(
            ["ps"], 0,
            stdout="  45 agy /opt/my tools/agy --print hello\n", stderr="")

        def lookup(pid):
            if pid == 45:
                return ah._read_ps(pid, run=lambda *a, **k: done)
            return {SELF: (90, ["python3"]), 90: (45, ["/bin/bash"])}.get(pid)

        self.assertTrue(ah.is_headless(pid=SELF, table=lookup))

    def test_ps_reader_returns_none_when_ps_fails_or_prints_nothing(self):
        failed = subprocess.CompletedProcess(["ps"], 1, stdout="", stderr="")
        empty = subprocess.CompletedProcess(["ps"], 0, stdout="\n", stderr="")
        for done in (failed, empty):
            with self.subTest(returncode=done.returncode, stdout=done.stdout):
                self.assertIsNone(ah._read_ps(123, run=lambda *a, **k: done))

    def test_process_info_uses_ps_where_proc_is_missing(self):
        with mock.patch.object(ah.os.path, "isdir", return_value=False), \
                mock.patch.object(ah, "_read_ps", return_value=(1, ["agy"])) as ps, \
                mock.patch.object(ah, "_read_proc") as proc:
            self.assertEqual(ah.process_info(123), (1, ["agy"]))
            ps.assert_called_once_with(123)
            proc.assert_not_called()
        with mock.patch.object(ah.os.path, "isdir", return_value=True), \
                mock.patch.object(ah, "_read_proc", return_value=(1, ["agy"])) as proc, \
                mock.patch.object(ah, "_read_ps") as ps:
            self.assertEqual(ah.process_info(123), (1, ["agy"]))
            proc.assert_called_once_with(123)
            ps.assert_not_called()


if __name__ == "__main__":
    unittest.main()
