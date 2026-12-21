"""config.example.json, the shape the README's key table documents.

What it pins: every key path of the example has a row in the README's key
table, and the example run through skill_values.py render prints no Stop or
Step line, so every key the skill's text reads is set in it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "config.example.json"
README = ROOT / "README.md"
RENDER = ROOT / "skills" / "journal" / "scripts" / "skill_values.py"

ROW = re.compile(r"^\| `([^`]+)` \|", re.MULTILINE)


def key_paths(node, prefix=""):
    """Every dotted key path of the example; objects are descended, lists
    and scalars are leaves."""
    paths = []
    for key, value in node.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            paths.extend(key_paths(value, f"{path}."))
        else:
            paths.append(path)
    return paths


class ConfigExample(unittest.TestCase):
    def setUp(self):
        self.example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.rows = ROW.findall(README.read_text(encoding="utf-8"))

    def test_every_example_key_has_a_readme_row(self):
        for path in key_paths(self.example):
            with self.subTest(key=path):
                self.assertTrue(
                    any(path == row or path.startswith(row + ".")
                        for row in self.rows),
                    f"no README key-table row for `{path}`",
                )

    def test_example_renders_without_a_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The example names prose-check; a stub on the PATH stands in for
            # the installed checker, so the test does not depend on the machine.
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            stub = bin_dir / "prose-check"
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)
            env = dict(os.environ, JOURNAL_CONFIG=str(EXAMPLE),
                       PYTHONDONTWRITEBYTECODE="1",
                       PATH=f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
            env.pop("XDG_CONFIG_HOME", None)
            done = subprocess.run(
                [sys.executable, str(RENDER), "render"],
                cwd=tmp, env=env, capture_output=True, text=True,
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        for line in done.stdout.splitlines():
            self.assertFalse(line.startswith("**Stop.**"), line)
            self.assertFalse(line.startswith("**Step"), line)
        # The optional log is shown and stays off, so a copy keeps session notes.
        self.assertIn("- `journal.log`: off.", done.stdout)
        self.assertIn("log", self.example["journal"])


if __name__ == "__main__":
    unittest.main()
