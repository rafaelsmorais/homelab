"""Exercise single-plugin reconciliation offline with fixture profile data."""

import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "mobile_connector", ROOT / "roles/hermes/files/mobile_connector.py"
)
connector = importlib.util.module_from_spec(SPEC)
# The guest uses the locked Ruamel dependency. The controller's only
# required YAML dependency is PyYAML, already present through Ansible.
with patch.dict("sys.modules", {
    "ruamel.yaml": SimpleNamespace(YAML=lambda **_: SimpleNamespace(load=yaml.safe_load)),
    "ruamel.yaml.error": SimpleNamespace(YAMLError=yaml.YAMLError),
}):
    SPEC.loader.exec_module(connector)

NAME = connector.NAME
REVISION = "a" * 40
VERSION = "2.1.0"


class MobileConnector(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "profile"
        self.plugin = self.home / "plugins" / NAME
        self.pending = self.root / "mobile-restart-pending"

    def write_install(self, *, revision=REVISION, enabled=True):
        self.plugin.mkdir(parents=True, exist_ok=True)
        (self.plugin / "plugin.yaml").write_text(f'name: {NAME}\nversion: "{VERSION}"\n')
        (self.plugin.parent / ".install-metadata.json").write_text(json.dumps({
            NAME: {
                "pinned": True, "revision": revision, "source": f"{connector.REPO}#{NAME}",
                "catalog": {"tier": "official", "sha": revision, "repo": connector.REPO, "name": NAME},
            },
        }))
        (self.home / "config.yaml").write_text(
            yaml.safe_dump({"plugins": {"enabled": [NAME] if enabled else [], "disabled": []}})
        )

    def converge(self, mode):
        return connector.converge(self.home, "fixture-hermes", REVISION, VERSION, mode)

    def test_preview_is_read_only_with_missing_or_disabled_plugin(self):
        with patch.object(connector, "run_hermes") as cli:
            self.assertEqual(self.converge("preview"), "install")
            self.assertFalse(self.home.exists())
            self.write_install(enabled=False)
            before = (self.home / "config.yaml").read_bytes()
            self.assertEqual(self.converge("preview"), "enable")
            self.assertEqual((self.home / "config.yaml").read_bytes(), before)
            self.assertFalse(self.pending.exists())
        cli.assert_not_called()

    def test_applies_only_official_pinned_install_then_becomes_idempotent(self):
        def install(home, argv, args):
            self.assertEqual(home, self.home)
            self.assertEqual(argv[-3:], ["--profile", "default", "plugins"])
            self.assertEqual(args, ["install", NAME, "--ref", REVISION, "--enable"])
            self.write_install()

        with patch.object(connector, "run_hermes", side_effect=install) as cli:
            self.assertEqual(self.converge("apply"), "install")
            self.assertTrue(self.pending.is_file())
            self.pending.unlink()
            self.assertEqual(self.converge("apply"), "ready")
            self.assertEqual(self.converge("verify"), "ready")
            self.assertFalse(self.pending.exists())
        cli.assert_called_once()

    def test_reenables_exact_pin_without_granting_tool_override(self):
        self.write_install(enabled=False)

        def enable(home, _argv, args):
            self.assertEqual(home, self.home)
            self.assertEqual(args, ["enable", NAME, "--no-allow-tool-override"])
            self.write_install()

        with patch.object(connector, "run_hermes", side_effect=enable) as cli:
            self.assertEqual(self.converge("apply"), "enable")
            self.assertTrue(self.pending.is_file())
        cli.assert_called_once()

    def test_preserves_conflicting_install(self):
        self.write_install(revision="b" * 40)
        with patch.object(connector, "run_hermes") as cli:
            with self.assertRaises(ValueError):
                self.converge("apply")
        cli.assert_not_called()
        self.assertFalse(self.pending.exists())
