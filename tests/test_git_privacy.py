"""Use a disposable local repository so no personal content enters these tests."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GitPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "core.hooksPath", ".unused")
        self.git("config", "commit.gpgSign", "false")
        shutil.copyfile(ROOT / ".gitignore", self.repo / ".gitignore")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "Initial")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo).decode().strip()

    def guard(self, mode, refs=""):
        return subprocess.run(
            [sys.executable, ROOT / ".githooks" / "check_privacy.py", mode],
            cwd=self.repo, input=refs, text=True, capture_output=True,
        )

    def test_force_add_and_intermediate_commits(self):
        base = self.git("rev-parse", "HEAD")
        filename = "prompts/system_prompt.txt"
        target = self.repo / filename
        target.parent.mkdir()
        target.write_text("test data", encoding="utf-8")
        self.git("add", "-f", filename)
        blocked = self.guard("index")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Privacy check blocked", blocked.stderr)
        self.assertNotIn(filename, blocked.stderr)

        self.git("commit", "-qm", "Synthetic intermediate commit")
        self.git("rm", "--cached", filename)
        self.git("commit", "-qm", "Clean tip")
        self.assertEqual(self.guard("index").returncode, 0)
        tip = self.git("rev-parse", "HEAD")
        zero = "0" * len(tip)
        for old in (zero, base):
            blocked = self.guard("push", f"HEAD {tip} refs/heads/main {old}\n")
            self.assertIn("Privacy check blocked", blocked.stderr)
            self.assertNotEqual(blocked.returncode, 0)
        clean = self.guard("push", f"HEAD {base} refs/heads/new {zero}\n")
        self.assertEqual(clean.returncode, 0, clean.stderr)
