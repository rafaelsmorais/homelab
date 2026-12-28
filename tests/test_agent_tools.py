import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "roles" / "agent_tools" / "files"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_release = load_script("check_release").check_release
verify_service = load_script("verify_service")


class CheckReleaseTests(unittest.TestCase):
    def test_requires_codex_auxiliary_with_expected_content_and_permission(self):
        content = b"simulated executable"
        digest = hashlib.sha256(content).hexdigest()
        auxiliary = "bin/codex-code-mode-host"
        executables = {"bin/codex": digest, auxiliary: digest}

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "bin").mkdir()
            codex = directory / "bin/codex"
            codex.write_bytes(content)
            codex.chmod(0o700)
            host = directory / auxiliary

            self.assertIn(auxiliary, check_release(directory, executables, {}, ""))
            host.write_bytes(content)
            host.chmod(0o600)
            self.assertIn(auxiliary, check_release(directory, executables, {}, ""))
            host.chmod(0o700)
            self.assertIsNone(check_release(directory, executables, {}, ""))
            host.write_bytes(b"other version")
            self.assertIn(auxiliary, check_release(directory, executables, {}, ""))

    def test_requires_managed_launcher_when_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            content = b"#!/bin/sh\nexec /bin/false\n"
            digest = hashlib.sha256(content).hexdigest()
            self.assertIn("(run)", check_release(directory, {}, {}, digest))
            launcher = directory / "run"
            launcher.write_bytes(content)
            os.chmod(launcher, 0o700)
            self.assertIsNone(check_release(directory, {}, {}, digest))


class VerifyServiceTests(unittest.TestCase):
    def test_public_and_additional_listeners_fail(self):
        local = "LISTEN 0 511 127.0.0.1:3773 0.0.0.0:*"
        wildcard = "LISTEN 0 511 0.0.0.0:3773 0.0.0.0:*"
        ipv6 = "LISTEN 0 511 [::]:3773 [::]:*"
        self.assertFalse(verify_service.check_listener([]))
        self.assertTrue(verify_service.check_listener([local]))
        for listeners in ([wildcard], [ipv6], [local, wildcard]):
            with self.subTest(listeners=listeners), self.assertRaises(SystemExit):
                verify_service.check_listener(listeners)

    def test_runtime_has_the_expected_policy_and_no_tunnel(self):
        policy_path = Path("/etc/t3code/policy.json")
        runtime = {
            "pid": 123,
            "serverVersion": "0.1.18",
            "host": "127.0.0.1",
            "port": 3773,
            "origin": "http://127.0.0.1:3773",
            "managedPolicy": {"source": str(policy_path), "fingerprint": "3e2d5e9af6c9"},
        }
        args = (123, "0.1.18", policy_path, "3e2d5e9af6c9")
        self.assertTrue(verify_service.verify_runtime(runtime, *args))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, managedPolicy=None), *args))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, pid=456), *args))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, privateNetworkOnly=True), *args))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, connectTunnel={}), *args))


if __name__ == "__main__":
    unittest.main()
