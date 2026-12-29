"""Offline checks for the Webapp's service ownership and SSH ingress."""

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "webapp_runtime", ROOT / "roles/hermes/files/webapp_runtime.py"
)
webapp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(webapp)


class WebappRuntime(unittest.TestCase):
    def test_access_guide_uses_a_reserved_example_origin(self):
        guide = (ROOT / "docs/hermes-access.md").read_text(encoding="utf-8")
        origins = re.findall(r"(?m)^[ \t]*hermes_webapp_public_url:[ \t]*(\S+)", guide)
        # Keep a mistakenly pasted address out of test output.
        self.assertTrue(
            origins and all(re.fullmatch(r"https://[a-z0-9-]+\.example\.invalid", value)
                            for value in origins),
            "Use a reserved example origin in the public Hermes access guide.",
        )

    def test_fresh_and_running_installations(self):
        self.assertTrue(webapp.safe_listener([], 0, require_active=False))
        self.assertFalse(webapp.safe_listener([], 0, require_active=True))
        self.assertFalse(webapp.safe_listener([], 345, require_active=True))
        row = 'LISTEN 0 128 127.0.0.1:9120 0.0.0.0:* users:(("hermes",pid=345,fd=8))'
        self.assertTrue(webapp.safe_listener([row], 345, require_active=True))
        for rows, pid in (
            ([row, row], 345),
            ([row.replace("127.0.0.1", "0.0.0.0")], 345),
            ([row.replace("127.0.0.1", "[::]")], 345),
            ([row], 34),
            ([row], 0),
            ([row.split(" users:")[0]], 345),
        ):
            for require_active in (False, True):
                with self.subTest(rows=rows, pid=pid, verify=require_active):
                    self.assertFalse(webapp.safe_listener(rows, pid, require_active=require_active))

    def test_example_ssh_only_forwards_the_webapp(self):
        config = ROOT / "docs/examples/hermes-relay.ssh_config"
        report = subprocess.run(
            ["ssh", "-G", "-F", config, "hermes-inlet"],
            capture_output=True, text=True, check=True, timeout=5,
        ).stdout.splitlines()
        forwards = [line for line in report if line.startswith(("localforward ", "remoteforward ", "dynamicforward "))]
        self.assertEqual(forwards, ["localforward [127.0.0.1]:912 [127.0.0.1]:9120"])
        self.assertIn("forwardagent no", report)
        self.assertIn("identityagent none", report)
        self.assertIn("exitonforwardfailure yes", report)
        self.assertTrue({"stricthostkeychecking true", "stricthostkeychecking yes"}.intersection(report))


class WebappInstaller(unittest.TestCase):
    """Exercise the actual shell installer with synthetic archives and no network."""

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "role home"
        self.root.mkdir()
        self.release = self.root / "release"
        curl = self.base / "curl"
        curl.write_text('#!/bin/sh\nset -eu\nwhile [ "$1" != --output ]; do shift; done\ncp -- "$3" "$2"\n')
        curl.chmod(0o700)
        fake_uv = f"""#!/bin/sh
set -eu
test "$UV_PROJECT_ENVIRONMENT" != ""
{shlex.quote(sys.executable)} -I - "$@" <<'PYTHON'
import os, pathlib, sys, venv
assert sys.argv[-2:] == ["--extra", "web"]
directory = pathlib.Path(os.environ["UV_PROJECT_ENVIRONMENT"])
venv.EnvBuilder(symlinks=True).create(directory)
site = next(directory.glob("lib/python*/site-packages"))
for mod in "aiohttp browser_harness openai quickjs fastapi python_multipart starlette uvicorn".split():
    (site / (mod + ".py")).touch()
(site / "ruamel").mkdir()
(site / "ruamel/yaml.py").write_text("YAML = None")
PYTHON
"""
        self.source_hash = "b" * 64
        self.arguments = ["bash", str(ROOT / "roles/hermes/files/install.sh"), str(self.release),
                          "1.2.3", "c" * 40, "3.14.9", "webapp"]
        for component, member, content in (
            ("source", "hermes_cli/webapp.py",
             "def webapp_dist_dir(root): return root / 'dist'\n"
             "def prepare_webapp_renderer(*a, **kw): raise AssertionError('unexpected build')\n"),
            ("python", "fixture", ""),
            ("uv", "uv", fake_uv),
        ):
            path = self.base / (component + ".tar.gz")
            with tarfile.open(path, "w:gz") as archive:
                self.add_member(archive, "package/" + member, content, executable=component == "uv")
            self.arguments.extend((str(path), hashlib.sha256(path.read_bytes()).hexdigest()))

    @staticmethod
    def add_member(archive, name, content="", *, executable=False, symlink=False):
        entry = tarfile.TarInfo(name)
        entry.mode = 0o700 if executable else 0o600
        if symlink:
            entry.type = tarfile.SYMTYPE
            entry.linkname = "index.html"
        entry.size = len(content.encode())
        archive.addfile(entry, io.BytesIO(content.encode()))

    def test_transfer_is_verified_before_publication(self):
        bundle = self.base / "browser fixture.tar.gz"
        for case in ("digest", "source", "symlink", "../escape", ".hermes-stale", "valid"):
            with self.subTest(case=case):
                receipt = dict(product="webapp", inputs=dict(sourceHash="wrong" if case == "source" else self.source_hash))
                with tarfile.open(bundle, "w:gz") as archive:
                    self.add_member(archive, "index.html", "fixture")
                    self.add_member(archive, "assets/app.js", "fixture")
                    self.add_member(archive, "hermes-build.json", json.dumps(receipt))
                    if case in ("symlink", "../escape", ".hermes-stale"):
                        self.add_member(archive, case, symlink=case == "symlink")
                checksum = "0" * 64 if case == "digest" else hashlib.sha256(bundle.read_bytes()).hexdigest()
                result = subprocess.run(
                    [*self.arguments, str(bundle), checksum, self.source_hash],
                    cwd=self.base, capture_output=True, text=True, timeout=20,
                    env={"PATH": f"{self.base}:/usr/bin:/bin", "HOME": str(self.base)},
                )
                if case != "valid":
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(list(self.root.glob("runtime.*")), [])
                    self.assertFalse(self.release.is_symlink())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((self.release / "source/install-stamp.json").is_file())
                    self.assertTrue((self.release / "source/dist/assets/app.js").is_file())
                self.assertFalse(list(self.root.glob("build.*")))
