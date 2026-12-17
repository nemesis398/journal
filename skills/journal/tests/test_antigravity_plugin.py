"""The Antigravity plugin manifest, its root hooks file and README section."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
REPO = SKILL.parents[1]
CLAUDE_MANIFEST = REPO / ".claude-plugin" / "plugin.json"
ANTIGRAVITY_MANIFEST = REPO / ".antigravity-plugin" / "plugin.json"
HOOKS = REPO / "hooks.json"
README = REPO / "README.md"


class Manifest(unittest.TestCase):
    def test_the_native_manifest_matches_the_claude_one(self):
        claude = json.loads(CLAUDE_MANIFEST.read_text(encoding="utf-8"))
        native = json.loads(ANTIGRAVITY_MANIFEST.read_text(encoding="utf-8"))
        for key in ("name", "version", "description"):
            self.assertEqual(native.get(key), claude.get(key), key)

    def test_the_root_hooks_file_runs_the_antigravity_stop_adapter(self):
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))
        self.assertEqual(hooks, {
            "journal": {
                "Stop": [
                    {
                        "type": "command",
                        "command": "python3 -B ./skills/journal/adapters/antigravity/stop.py",
                        "timeout": 30,
                    }
                ]
            }
        })

    def test_the_readme_has_the_antigravity_section(self):
        text = README.read_text(encoding="utf-8")
        self.assertIn("\n## Antigravity\n", text)
        section = text.split("\n## Antigravity\n", 1)[1].split("\n## ", 1)[0]
        self.assertIn("agy plugin install https://github.com/nemesis398/journal", section)
        self.assertIn("Stop", section)
        self.assertIn("unproven", section.lower())

    def test_agy_validates_the_plugin_strict(self):
        agy = shutil.which("agy")
        if not agy:
            self.skipTest("agy is not on PATH; skipping the strict Antigravity manifest check")
        done = subprocess.run(
            [agy, "plugin", "validate", "--strict", "--json", str(REPO)],
            capture_output=True, text=True)
        report = json.loads(done.stdout)
        findings = report.get("findings", [])
        self.assertEqual([f for f in findings if f.get("severity") == "error"], [], report)
        # The repository keeps Claude Code's AGENTS.md and hooks/hooks.json at
        # the root, so agy warns that it never loads them. Every other warning
        # or error fails this test.
        claude_only = {("AGENTS.md", "never loaded: plugins load rules only from "
                         "rules/. Move it to rules/AGENTS.md"),
                       ("hooks/hooks.json", "never loaded: plugin hooks are read only "
                        "from hooks.json at the plugin root")}
        warnings = [f for f in findings if f.get("severity") == "warning"]
        for finding in warnings:
            with self.subTest(file=finding.get("file")):
                self.assertIn((finding.get("file"), finding.get("message")), claude_only)
        if warnings:
            self.assertEqual(done.returncode, 1, done.stderr)
        else:
            self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
