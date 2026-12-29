"""Converge the single pinned Hermes Mobile connector without inspecting pairing data."""

import json
from pathlib import Path
import stat
import subprocess
import sys

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError


NAME = "hermes-mobile-app-connector"
REPO = "https://github.com/NousResearch/hermes-official-plugins"


def regular_file_present(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular connector file")
    return True


def read_mapping(path, *, required=False, is_json=False):
    if not regular_file_present(path):
        if required:
            raise ValueError("Missing connector file")
        return {}
    content = path.read_text(encoding="utf-8-sig")
    document = json.loads(content) if is_json else YAML(typ="safe").load(content)
    if document is None and not is_json:
        return {}
    if not isinstance(document, dict):
        raise ValueError("Expected a mapping")
    return document


def connector_state(home, revision, version):
    plugins = home / "plugins"
    target = plugins / NAME
    metadata = plugins / ".install-metadata.json"
    config_path = home / "config.yaml"
    if any(path.is_symlink() for path in (home, plugins, target)):
        raise ValueError("Unexpected symlink in the connector install path")

    config = read_mapping(config_path).get("plugins") or {}
    entry = (config.get("entries") or {}).get(NAME) or {}
    if entry.get("allow_tool_override") or entry.get("granted_capabilities"):
        raise ValueError("The installed connector has existing capability grants")

    records = read_mapping(metadata, is_json=True)
    if not target.exists() and NAME not in records:
        return "install"

    record = records.get(NAME)
    if not isinstance(record, dict) or not isinstance(record.get("catalog"), dict):
        raise ValueError("Missing or malformed connector installation record")
    catalog = record["catalog"]
    # Hermes records the installed commit in sha. The separate catalog pin
    # may be empty if --ref selects a previously reviewed release.
    expected_catalog = {"name": NAME, "repo": REPO, "sha": revision, "tier": "official"}
    if (record.get("revision") != revision or record.get("pinned") is not True
            or record.get("source") != f"{REPO}#{NAME}" or record.get("allow_removed")
            or any(catalog.get(key) != value for key, value in expected_catalog.items())):
        raise ValueError("An independent connector installation already occupies the plugin path")

    manifest = read_mapping(target / "plugin.yaml", required=True)
    if manifest.get("name") != NAME or manifest.get("version") != version:
        raise ValueError("The installed connector manifest differs from the pinned manifest")
    enabled = config.get("enabled") or []
    disabled = config.get("disabled") or []
    if not isinstance(enabled, list) or not isinstance(disabled, list):
        raise ValueError("Expected lists for enabled and disabled plugins")
    if NAME not in enabled or NAME in disabled:
        return "enable"
    return "ready"


def converge(home, launcher, revision, version, mode):
    pending = home.parent / "mobile-restart-pending"
    restart_pending = regular_file_present(pending)
    state = connector_state(home, revision, version)
    if mode == "preview":
        return state
    if mode == "verify":
        if state != "ready":
            raise ValueError("The pinned connector is not installed and enabled")
        if restart_pending:
            raise ValueError("The connector is awaiting a gateway restart")
        return state
    if mode != "apply":
        raise ValueError("Unknown connector operation")

    argv = [sys.executable, "-IB", launcher, "--profile", "default", "plugins"]
    if state != "ready":
        # Keep the restart pending if the play stops between the CLI command
        # and the existing systemd reconciliation task.
        if not restart_pending:
            pending.touch(mode=0o600, exist_ok=False)
    if state == "install":
        run_hermes(home, argv, ["install", NAME, "--ref", revision, "--enable"])
    if state != "ready" and connector_state(home, revision, version) == "enable":
        run_hermes(home, argv, ["enable", NAME, "--no-allow-tool-override"])
    if connector_state(home, revision, version) != "ready":
        raise ValueError("Hermes did not activate the pinned connector")
    return state


def run_hermes(home, argv, args):
    subprocess.run(
        [*argv, *args], cwd=home.parent, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300, check=True,
    )


if __name__ == "__main__":
    try:
        profile, launcher, revision, version, mode = sys.argv[1:]
        print(converge(Path(profile), launcher, revision, version, mode))
    except (AttributeError, KeyError, OSError, ValueError, YAMLError, subprocess.SubprocessError):
        raise SystemExit("Could not converge the pinned Hermes Mobile connector") from None
