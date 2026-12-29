"""Exercise the publication checks in a disposable repository."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PrivacyAudit(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {
            "HOME": str(self.work),
            "PATH": os.pathsep.join((str(ROOT / ".venv/bin"), os.environ["PATH"])),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        for name in (".gitignore", ".gitleaks.toml", "Makefile"):
            shutil.copyfile(ROOT / name, self.work / name)
        self.command("git", "init", "-q")

    def command(self, *args, check=True):
        return subprocess.run(args, cwd=self.work, env=self.env, capture_output=True,
                              text=True, check=check, timeout=15)

    def test_private_binary_is_blocked_even_after_removal(self):
        folder = self.work / "local"
        folder.mkdir()
        image = folder / "private-qr.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n\x00fixture")
        self.command("git", "add", "-f", "local")
        for stage in ("index", "history"):
            with self.subTest(stage=stage):
                if stage == "history":
                    self.command("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                 "commit", "-qm", "Synthetic binary")
                    image.unlink()
                    self.command("git", "add", "-u")
                result = self.command("make", "audit", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("private operator paths", result.stderr)
                self.assertNotIn(image.name, result.stdout + result.stderr)

    def test_audit_detects_private_values_and_accepts_reserved_examples(self):
        if not shutil.which("gitleaks", path=self.env["PATH"]):
            self.skipTest("Install Gitleaks to exercise the publication rules")
        sample = self.work / "example.md"
        sample.write_text("https://agent.example.invalid\nagent@node.example.invalid\n192.0.2.1\n")
        self.command("git", "add", sample.name)
        self.command("make", "audit")
        sample.write_text("\n".join((
            ".".join(("node", "fixture", "ts", "net")),
            ".".join(("100", "64", "0", "1")),
            "/".join(("", "home", "fixture", "project")),
            "@".join(("fixture", "private.test")),
        )))
        self.command("git", "add", sample.name)
        result = self.command("gitleaks", "git", "--pre-commit", "--staged", "--redact=100",
                              "--report-path", "report.json", ".", check=False)
        self.assertEqual(result.returncode, 1)
        findings = json.loads((self.work / "report.json").read_text())
        self.assertEqual({item["RuleID"] for item in findings}, {
            "homelab-magicdns", "homelab-private-address", "homelab-user-home", "homelab-email",
        })
