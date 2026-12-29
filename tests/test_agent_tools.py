import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "roles" / "agent_tools" / "files"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_release = load_script("check_release").check_release
verify_service = load_script("verify_service")
manage_policy = load_script("manage_policy")

ROLE_POLICY = {"schemaVersion": 1, "organization": "Homelab", "limits": {"connect": False}}
ROLE_POLICY_COMPACT = json.dumps(ROLE_POLICY, separators=(",", ":"))
ROLE_POLICY_FP = hashlib.sha256(ROLE_POLICY_COMPACT.encode()).hexdigest()[:12]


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
            "managedPolicy": {"source": str(policy_path), "fingerprint": ROLE_POLICY_FP},
        }
        args = (123, "0.1.18", policy_path, ROLE_POLICY_FP)
        self.assertTrue(verify_service.verify_runtime(runtime, *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(["not", "a", "dict"], *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(None, *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, managedPolicy=None), *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, managedPolicy="invalid"), *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, pid=456), *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, pid=True), *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, privateNetworkOnly=True), *args, connect_enabled=False))
        self.assertFalse(verify_service.verify_runtime(dict(runtime, connectTunnel={}), *args, connect_enabled=False))

    def test_runtime_allows_valid_connect_tunnel_without_policy_when_enabled(self):
        policy_path = Path("/etc/t3code/policy.json")
        runtime = {
            "pid": 123,
            "serverVersion": "0.1.18",
            "host": "127.0.0.1",
            "port": 3773,
            "origin": "http://127.0.0.1:3773",
            "managedPolicy": None,
        }
        args = (123, "0.1.18", policy_path, None)
        self.assertTrue(verify_service.verify_runtime(runtime, *args, connect_enabled=True))
        self.assertFalse(verify_service.verify_runtime("not-an-object", *args, connect_enabled=True))

        # Explicit managedPolicy: null is required; missing key must fail.
        missing_policy = dict(runtime)
        del missing_policy["managedPolicy"]
        self.assertFalse(verify_service.verify_runtime(missing_policy, *args, connect_enabled=True))

        tunnel = {"pid": 999, "hostname": "env.example.invalid", "unreachable": False}
        self.assertTrue(verify_service.verify_runtime(dict(runtime, connectTunnel=tunnel), *args, connect_enabled=True))
        for bad_tunnel in (
            {},
            "invalid",
            {"pid": 999, "hostname": "env.example.invalid"},
            {"pid": 0, "hostname": "env.example.invalid", "unreachable": False},
            {"pid": True, "hostname": "env.example.invalid", "unreachable": False},
            {"pid": 999, "hostname": "   ", "unreachable": False},
            {"pid": 999, "hostname": "localhost", "unreachable": False},
            {"pid": 999, "hostname": "env.example.invalid\n", "unreachable": False},
            {"pid": 999, "hostname": "https://env.example.invalid", "unreachable": False},
            {"pid": 999, "hostname": "env.example.invalid", "unreachable": "false"},
            {"pid": 999, "hostname": "env.example.invalid", "unreachable": False, "extra": 1},
        ):
            with self.subTest(bad_tunnel=bad_tunnel):
                self.assertFalse(
                    verify_service.verify_runtime(dict(runtime, connectTunnel=bad_tunnel), *args, connect_enabled=True)
                )

        self.assertFalse(
            verify_service.verify_runtime(
                dict(runtime, managedPolicy={"source": str(policy_path), "fingerprint": ROLE_POLICY_FP}),
                *args,
                connect_enabled=True,
            )
        )
        self.assertFalse(verify_service.verify_runtime(dict(runtime, privateNetworkOnly=True), *args, connect_enabled=True))

    def test_policy_file_verification_rejects_fifo_symlinks_and_loose_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            etc = base / "etc/t3code"
            etc.mkdir(parents=True)
            policy = etc / "policy.json"

            # Enabled mode expects no machine policy file, symlink, or FIFO.
            self.assertIsNone(verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=True))
            policy.write_text(ROLE_POLICY_COMPACT + "\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=True)
            policy.unlink()
            policy.symlink_to(etc / "missing.json")
            with self.assertRaises(SystemExit):
                verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=True)
            policy.unlink()

            # Disabled mode requires a regular policy file with strict JSON matching.
            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            self.assertEqual(
                verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=False),
                ROLE_POLICY_FP,
            )

            # Reject boolean/int substitution and duplicate keys.
            for bad_json in (
                '{"schemaVersion": true, "organization": "Homelab", "limits": {"connect": 0}}\n',
                '{"schemaVersion": 1, "organization": "Homelab", "limits": {"connect": true, "connect": false}}\n',
                '{"schemaVersion": 1, "organization": "Other"}\n',
            ):
                with self.subTest(bad_json=bad_json):
                    policy.write_text(bad_json, encoding="utf-8")
                    with self.assertRaises(SystemExit):
                        verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=False)

            # Reject FIFO without hanging.
            policy.unlink()
            os.mkfifo(policy)
            with self.assertRaises(SystemExit):
                verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=False)
            policy.unlink()

            # Reject symlinks and symlinked parent directories.
            target = base / "target.json"
            target.write_text(ROLE_POLICY_COMPACT + "\n", encoding="utf-8")
            policy.symlink_to(target)
            with self.assertRaises(SystemExit):
                verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=False)
            policy.unlink()

            link_dir = base / "link-dir"
            link_dir.symlink_to(etc)
            with self.assertRaises(SystemExit):
                verify_service.verify_policy_file(link_dir / "policy.json", ROLE_POLICY_COMPACT, connect_enabled=True)

            # Reject leftover staged removal artifact in enabled mode.
            staged = etc / ".policy.json.removing.99999.deadbeef"
            staged.write_text(ROLE_POLICY_COMPACT + "\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                verify_service.verify_policy_file(policy, ROLE_POLICY_COMPACT, connect_enabled=True)
            staged.unlink()

    def test_runtime_state_works_when_t3_home_is_a_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real_t3 = base / "mounted-t3"
            (real_t3 / "userdata").mkdir(parents=True)
            home = base / "home"
            home.mkdir()
            (home / ".t3").symlink_to(real_t3)
            state_path = home / ".t3/userdata/server-runtime.json"
            runtime = {
                "pid": 123,
                "serverVersion": "0.1.18",
                "host": "127.0.0.1",
                "port": 3773,
                "origin": "http://127.0.0.1:3773",
                "managedPolicy": None,
            }
            state_path.write_text(json.dumps(runtime), encoding="utf-8")
            loaded = verify_service.read_bounded_json(state_path)
            self.assertTrue(
                verify_service.verify_runtime(
                    loaded, 123, "0.1.18", Path("/etc/t3code/policy.json"), None, connect_enabled=True
                )
            )


class ManagePolicyConcurrencyTests(unittest.TestCase):
    def test_concurrent_external_policy_is_preserved_in_both_modes(self):
        external = json.dumps({"schemaVersion": 1, "organization": "External", "limits": {"connect": True}}) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            base.chmod(0o700)
            etc = base / "etc"
            etc.mkdir(mode=0o755)
            policy_dir = etc / "t3code"
            policy_dir.mkdir(mode=0o755)
            policy = policy_dir / "policy.json"
            uid = os.getuid()

            # 1. ensure_absent: external policy atomically replaces legacy policy before removal.
            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            policy.chmod(0o644)

            def swap_external():
                replacement = policy_dir / ".ext.tmp"
                replacement.write_text(external, encoding="utf-8")
                replacement.chmod(0o644)
                os.replace(replacement, policy)

            with self.assertRaises(SystemExit):
                manage_policy.ensure_absent(
                    policy, ROLE_POLICY_COMPACT, uid, _before_mutate=swap_external
                )
            self.assertEqual(policy.read_text(encoding="utf-8"), external)

            # 2. ensure_present: external policy appears while temp file is being prepared.
            policy.unlink()

            def create_external():
                policy.write_text(external, encoding="utf-8")
                policy.chmod(0o644)

            with self.assertRaises(SystemExit):
                manage_policy.ensure_present(
                    policy, ROLE_POLICY_COMPACT, uid, _before_mutate=create_external
                )
            self.assertEqual(policy.read_text(encoding="utf-8"), external)

            # 3. ensure_absent: concurrent open writer holding an in-place fd blocks removal via F_SETLEASE.
            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            policy.chmod(0o644)
            writer_fd = os.open(policy, os.O_WRONLY)
            try:
                with self.assertRaises(SystemExit):
                    manage_policy.ensure_absent(policy, ROLE_POLICY_COMPACT, uid)
                # Simulate the writer finishing its in-place save after removal refused.
                os.ftruncate(writer_fd, 0)
                os.lseek(writer_fd, 0, os.SEEK_SET)
                os.write(writer_fd, external.encode("utf-8"))
            finally:
                os.close(writer_fd)
            self.assertEqual(policy.read_text(encoding="utf-8"), external)

            # 4. Interrupted staged removal leftover blocks inspect, ensure_absent, and ensure_present.
            policy.unlink()
            leftover = policy_dir / ".policy.json.removing.99999.deadbeef"
            leftover.write_text(external, encoding="utf-8")
            leftover.chmod(0o644)
            for fn in (manage_policy.inspect_policy, manage_policy.ensure_absent, manage_policy.ensure_present):
                with self.subTest(leftover=fn.__name__), self.assertRaises(SystemExit):
                    fn(policy, ROLE_POLICY_COMPACT, uid)
            self.assertEqual(leftover.read_text(encoding="utf-8"), external)
            leftover.unlink()

            # 5. Concurrent reader triggering SIGIO lease break rolls back cleanly instead of dying.
            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            policy.chmod(0o644)

            def open_staged_reader(staged_path):
                # Opening the staged file from another process breaks the lease via SIGIO without blocking.
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        "import os, sys\n"
                        "try:\n"
                        "    os.close(os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK))\n"
                        "except BlockingIOError:\n"
                        "    pass\n",
                        str(staged_path),
                    ]
                )
                proc.wait(timeout=5)

            with self.assertRaises(SystemExit):
                manage_policy.ensure_absent(
                    policy, ROLE_POLICY_COMPACT, uid, _after_lease=open_staged_reader
                )
            self.assertTrue(policy.is_file())
            self.assertEqual(json.loads(policy.read_text(encoding="utf-8")), ROLE_POLICY)

            # 6. Stale .policy.json.tmp.* hard link from interrupted publish self-heals on retry,
            #    while an unrelated extra hard link still fails consistently across inspect, preview, and apply.
            stale_tmp = policy_dir / ".policy.json.tmp.99999.deadbeef"
            os.link(policy, stale_tmp)
            self.assertEqual(
                manage_policy.inspect_policy(policy, ROLE_POLICY_COMPACT, uid)["status"],
                "role_owned",
            )
            self.assertTrue(
                manage_policy.ensure_present(policy, ROLE_POLICY_COMPACT, uid, check_only=True)["changed"]
            )
            self.assertTrue(
                manage_policy.ensure_present(policy, ROLE_POLICY_COMPACT, uid, check_only=False)["changed"]
            )
            self.assertFalse(stale_tmp.exists())
            self.assertEqual(policy.stat().st_nlink, 1)

            os.link(policy, stale_tmp)
            self.assertTrue(
                manage_policy.ensure_absent(policy, ROLE_POLICY_COMPACT, uid, check_only=True)["changed"]
            )
            self.assertTrue(
                manage_policy.ensure_absent(policy, ROLE_POLICY_COMPACT, uid, check_only=False)["changed"]
            )
            self.assertFalse(policy.exists())
            self.assertFalse(stale_tmp.exists())

            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            policy.chmod(0o644)
            unrelated_link = policy_dir / "backup-policy.json"
            os.link(policy, unrelated_link)
            try:
                with self.assertRaises(SystemExit):
                    manage_policy.inspect_policy(policy, ROLE_POLICY_COMPACT, uid)
                with self.assertRaises(SystemExit):
                    manage_policy.ensure_absent(policy, ROLE_POLICY_COMPACT, uid, check_only=True)
                with self.assertRaises(SystemExit):
                    manage_policy.ensure_absent(policy, ROLE_POLICY_COMPACT, uid, check_only=False)
            finally:
                unrelated_link.unlink()

            # 7. Concurrent FileExistsError during mkdir does not alter an existing directory's mode.
            policy.unlink()
            policy_dir.rmdir()

            def create_restricted_dir():
                policy_dir.mkdir(mode=0o700)

            with self.assertRaises(SystemExit):
                manage_policy.ensure_present(
                    policy, ROLE_POLICY_COMPACT, uid, _before_mkdir=create_restricted_dir
                )
            self.assertEqual(policy_dir.stat().st_mode & 0o777, 0o700)
            policy_dir.chmod(0o755)

    def test_runtime_drift_waits_for_delayed_startup_publication_without_spurious_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state_path = base / "server-runtime.json"
            policy_path = base / "policy.json"
            counter = base / "calls"
            counter.write_text("0\n", encoding="utf-8")
            systemctl = base / "systemctl"
            # On the 3rd probe, publish server-runtime.json for the active PID (simulating Type=simple startup).
            systemctl.write_text(
                "#!/bin/sh\n"
                "set -eu\n"
                'n=$(( $(cat "$COUNTER") + 1 ))\n'
                'echo "$n" > "$COUNTER"\n'
                'if [ "$n" -eq 3 ]; then\n'
                '  printf \'{"pid":4242,"managedPolicy":null}\' > "$STATE_PATH"\n'
                "fi\n"
                'printf "ActiveState=active\\nMainPID=4242\\n"\n',
                encoding="utf-8",
            )
            systemctl.chmod(0o700)

            old_counter = os.environ.get("COUNTER")
            old_state = os.environ.get("STATE_PATH")
            os.environ["COUNTER"] = str(counter)
            os.environ["STATE_PATH"] = str(state_path)
            try:
                # Missing state initially -> transitions to aligned once PID 4242 publishes.
                self.assertEqual(
                    manage_policy.check_runtime_drift(
                        state_path,
                        policy_path,
                        ROLE_POLICY_COMPACT,
                        True,
                        str(systemctl),
                        startup_timeout=2.0,
                        poll_interval=0.02,
                    ),
                    "aligned",
                )
                self.assertEqual(int(counter.read_text(encoding="utf-8").strip()), 3)

                # Stale PID initially -> waits and aligns when PID 4242 publishes.
                counter.write_text("0\n", encoding="utf-8")
                state_path.write_text('{"pid":1111,"managedPolicy":{"source":"old","fingerprint":"abc"}}', encoding="utf-8")
                self.assertEqual(
                    manage_policy.check_runtime_drift(
                        state_path,
                        policy_path,
                        ROLE_POLICY_COMPACT,
                        True,
                        str(systemctl),
                        startup_timeout=2.0,
                        poll_interval=0.02,
                    ),
                    "aligned",
                )
                self.assertEqual(int(counter.read_text(encoding="utf-8").strip()), 3)

                # Same PID with genuinely diverged policy returns drift immediately on first probe.
                counter.write_text("0\n", encoding="utf-8")
                state_path.write_text('{"pid":4242,"managedPolicy":{"source":"old","fingerprint":"abc"}}', encoding="utf-8")
                self.assertEqual(
                    manage_policy.check_runtime_drift(
                        state_path,
                        policy_path,
                        ROLE_POLICY_COMPACT,
                        True,
                        str(systemctl),
                        startup_timeout=2.0,
                        poll_interval=0.02,
                    ),
                    "drift",
                )
                self.assertEqual(int(counter.read_text(encoding="utf-8").strip()), 1)
            finally:
                if old_counter is None:
                    os.environ.pop("COUNTER", None)
                else:
                    os.environ["COUNTER"] = old_counter
                if old_state is None:
                    os.environ.pop("STATE_PATH", None)
                else:
                    os.environ["STATE_PATH"] = old_state

    def test_rejects_non_0644_policy_non_traversable_dir_and_writable_ancestor(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            base.chmod(0o700)
            etc = base / "etc"
            etc.mkdir(mode=0o755)
            policy_dir = etc / "t3code"
            policy_dir.mkdir(mode=0o755)
            policy = policy_dir / "policy.json"
            uid = os.getuid()

            # Mode 0600 is readable by owner (like 0000 for root) but must never be treated as role-owned.
            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            policy.chmod(0o600)
            for fn in (manage_policy.inspect_policy, manage_policy.ensure_absent, manage_policy.ensure_present):
                with self.subTest(fn=fn.__name__), self.assertRaises(SystemExit):
                    fn(policy, ROLE_POLICY_COMPACT, uid)
            self.assertEqual(policy.stat().st_mode & 0o777, 0o600)

            # Non-traversable policy directory (0700) must fail without modifying its mode.
            policy.unlink()
            policy_dir.chmod(0o700)
            try:
                for fn in (manage_policy.inspect_policy, manage_policy.ensure_absent, manage_policy.ensure_present):
                    with self.subTest(dir_0700=fn.__name__), self.assertRaises(SystemExit):
                        fn(policy, ROLE_POLICY_COMPACT, uid)
                self.assertEqual(policy_dir.stat().st_mode & 0o777, 0o700)
            finally:
                policy_dir.chmod(0o755)

            # Writable ancestor above an existing policy directory must fail in all modes.
            policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
            policy.chmod(0o644)
            etc.chmod(0o775)
            try:
                for fn in (manage_policy.inspect_policy, manage_policy.ensure_absent, manage_policy.ensure_present):
                    with self.subTest(ancestor=fn.__name__), self.assertRaises(SystemExit):
                        fn(policy, ROLE_POLICY_COMPACT, uid)
            finally:
                etc.chmod(0o755)


class AgentToolsPlaybookTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base.chmod(0o700)
        self.etc_root = self.base / "etc"
        self.etc_root.mkdir(mode=0o755)
        self.policy_dir = self.etc_root / "t3code"
        self.policy = self.policy_dir / "policy.json"
        self.home = self.base / "home"
        (self.home / ".config/systemd/user").mkdir(parents=True, mode=0o700)
        (self.home / ".t3/userdata").mkdir(parents=True, mode=0o700)
        self.runtime_file = self.home / ".t3/userdata/server-runtime.json"
        self.bin_dir = self.base / "bin"
        self.bin_dir.mkdir(mode=0o700)
        self.actions = self.base / "systemctl-actions"
        self.active_state_file = self.base / "active-state"
        self.active_state_file.write_text("inactive\n", encoding="utf-8")
        self.main_pid_file = self.base / "main-pid"
        self.main_pid_file.write_text("0\n", encoding="utf-8")
        self.fake_systemctl = self.bin_dir / "systemctl"
        self.fake_systemctl.write_text(
            "#!/bin/sh\n"
            "set -eu\n"
            'case " $* " in\n'
            '  *" --property=NeedDaemonReload "*) echo no ;;\n'
            '  *" --property=ActiveState --property=MainPID "*)\n'
            '    printf "ActiveState=%s\\nMainPID=%s\\n" "$(cat "$ACTIVE_STATE_FILE")" "$(cat "$MAIN_PID_FILE")" ;;\n'
            '  *" show "*)\n'
            '    printf "LoadState=loaded\\nActiveState=%s\\nUnitFileState=enabled\\n" "$(cat "$ACTIVE_STATE_FILE")" ;;\n'
            '  *" is-enabled "*) echo enabled ;;\n'
            '  *" restart "*)\n'
            '    echo restart >> "$ACTIONS"\n'
            '    echo active > "$ACTIVE_STATE_FILE"\n'
            '    if [ -n "${ON_RESTART_RUNTIME:-}" ]; then cp "$ON_RESTART_RUNTIME" "$RUNTIME_FILE"; fi ;;\n'
            '  *" start "*)\n'
            '    echo start >> "$ACTIONS"\n'
            '    echo active > "$ACTIVE_STATE_FILE" ;;\n'
            '  *" daemon-reload "*) : ;;\n'
            '  *) exit 1 ;;\n'
            "esac\n",
            encoding="utf-8",
        )
        self.fake_systemctl.chmod(0o700)
        self.inventory = self.base / "inventory.yml"
        self.inventory.write_text("all:\n  hosts:\n    localhost:\n", encoding="utf-8")

    def run_role(
        self,
        tasks_from,
        *,
        policy_path=None,
        t3_connect=True,
        owner_uid=None,
        check=False,
        diff=False,
        ok=True,
        on_restart_runtime=None,
        extra_vars=None,
    ):
        playbook = self.base / "test.yml"
        role_vars = {
            "agent_tools_policy_path": str(policy_path or self.policy),
            "agent_tools_policy_become": False,
            "agent_tools_policy_owner_uid": os.getuid() if owner_uid is None else owner_uid,
            "agent_tools_systemctl": str(self.fake_systemctl),
            "agent_tools_system_path": f"{self.bin_dir}:/usr/bin:/bin",
        }
        playbook.write_text(
            yaml.safe_dump(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            "ansible_python_interpreter": sys.executable,
                            "ansible_remote_tmp": str(self.base / "ansible-tmp"),
                            "ansible_user": "agent",
                            "ansible_facts": {
                                "distribution": "Debian",
                                "distribution_major_version": "13",
                                "architecture": "x86_64",
                                "user_uid": os.getuid(),
                                "user_id": "agent",
                                "user_dir": str(self.home),
                            },
                            "agent_tools_t3_connect": t3_connect,
                        },
                        "tasks": [
                            {
                                "ansible.builtin.include_role": {
                                    "name": "agent_tools",
                                    "tasks_from": tasks_from,
                                },
                                "vars": role_vars,
                            }
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )
        command = [Path(sys.executable).with_name("ansible-playbook"), "-i", self.inventory]
        if extra_vars:
            command.extend(["--extra-vars", json.dumps(extra_vars)])
        if check:
            command.append("--check")
        if diff:
            command.append("--diff")
        env = dict(
            os.environ,
            ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"),
            ANSIBLE_HOME=str(self.base / "ansible"),
            ANSIBLE_NOCOLOR="1",
            ACTIONS=str(self.actions),
            ACTIVE_STATE_FILE=str(self.active_state_file),
            MAIN_PID_FILE=str(self.main_pid_file),
            RUNTIME_FILE=str(self.runtime_file),
        )
        if on_restart_runtime is not None:
            env["ON_RESTART_RUNTIME"] = str(on_restart_runtime)
        result = subprocess.run(
            [*command, playbook],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, output)
        return output

    def write_runtime(self, path, *, pid=123, managed_policy=None, connect_tunnel=None):
        data = {
            "pid": pid,
            "serverVersion": "0.1.18",
            "host": "127.0.0.1",
            "port": 3773,
            "origin": "http://127.0.0.1:3773",
            "managedPolicy": managed_policy,
        }
        if connect_tunnel is not None:
            data["connectTunnel"] = connect_tunnel
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_github_ssh_drop_in_is_scoped_repeatable_and_verified_offline(self):
        import pwd

        ssh_dir = self.etc_root / "ssh"
        drop_ins = ssh_dir / "ssh_config.d"
        drop_ins.mkdir(parents=True)
        config = ssh_dir / "ssh_config"
        config.write_text(f"Include {drop_ins}/*.conf\n")
        user = pwd.getpwuid(os.getuid()).pw_name
        options = {
            "ansible_user": user,
            "agent_tools_ssh_dir": str(ssh_dir),
            "agent_tools_ssh_become": False,
            "agent_tools_ssh_owner": os.getuid(),
            "agent_tools_ssh_group": os.getgid(),
            "agent_tools_ssh_args": ["-F", str(config)],
        }
        self.assertIn("changed=1", self.run_role("github_ssh", check=True, extra_vars=options))
        self.assertEqual(list(drop_ins.iterdir()), [])
        self.assertFalse((ssh_dir / "homelab-github-host-key").exists())
        self.assertIn("changed=1", self.run_role("github_ssh", extra_vars=options))
        self.assertIn("changed=0", self.run_role("github_ssh", extra_vars=options))
        self.assertIn("changed=0", self.run_role("github_ssh", check=True, extra_vars=options))
        verify = dict(options, agent_tools_ssh_verify=True)
        self.assertIn("changed=0", self.run_role("github_ssh", extra_vars=verify))

        def effective(login, host):
            return subprocess.check_output(
                ["ssh", "-F", config, "-G", "-l", login, host], stderr=subprocess.DEVNULL, text=True
            ).splitlines()

        github = effective("git", "github.com")
        self.assertIn("hostname ssh.github.com", github)
        self.assertIn("port 443", github)
        self.assertIn("hostkeyalgorithms ssh-ed25519", github)
        self.assertIn("fingerprinthash SHA256", github)
        for target in (("other", "github.com"), ("git", "other.example.invalid")):
            settings = effective(*target)
            self.assertIn("port 22", settings)
            self.assertFalse(any(line.startswith("knownhostscommand ") for line in settings))

        original = config.read_text()
        personal = (
            "Host github.com\n"
            "  HostKeyAlias [ssh.github.com]:443\n"
            "  IdentityFile ~/.ssh/example-identity\n"
            "  IdentitiesOnly yes\n"
            "Host *\n"
        )
        config.write_text(personal + original)
        self.assertIn("changed=0", self.run_role("github_ssh", extra_vars=verify))
        self.assertEqual(config.read_text(), personal + original)
        for setting in ("Port 22", "FingerprintHash md5", "HostKeyAlias alternate"):
            with self.subTest(setting=setting):
                config.write_text(f"Host github.com\n  {setting}\nHost *\n" + original)
                self.run_role("github_ssh", extra_vars=verify, ok=False)
        config.write_text(original)
        helper = ssh_dir / "homelab-github-host-key"
        helper.write_text("exit 0\n")
        self.run_role("github_ssh", extra_vars=verify, ok=False)
        self.assertEqual(helper.read_text(), "exit 0\n")

    def test_github_host_key_requires_published_ed25519_fingerprint(self):
        helper = SCRIPTS / "homelab-github-host-key"
        pin = "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"

        def probe(reason, algorithm, fingerprint):
            return subprocess.run(
                ["/bin/sh", helper, reason, algorithm, fingerprint, "test-only"],
                text=True, capture_output=True,
            )

        order = probe("ORDER", "NONE", "NONE")
        self.assertEqual((order.returncode, order.stdout), (0, ""))
        accepted = probe("HOSTNAME", "ssh-ed25519", pin)
        self.assertEqual(accepted.returncode, 0)
        self.assertEqual(accepted.stdout, "[ssh.github.com]:443 ssh-ed25519 test-only\n")
        for algorithm, fingerprint in (("ssh-rsa", pin), ("ssh-ed25519", pin + "x")):
            rejected = probe("HOSTNAME", algorithm, fingerprint)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(rejected.stdout, "")

    def test_github_cli_preflight_respects_selection_and_independent_commands(self):
        command = self.home / ".local/bin/gh"
        command.parent.mkdir(parents=True)
        root = self.home / ".local/share/agent-tools"
        (root / "gh-other").mkdir(parents=True)
        outside = root.parent / "independent"
        outside.write_bytes(b"independent")
        outside.chmod(0o700)
        invalid = self.run_role("prerequisites", extra_vars={"agent_tools_github_cli": "false"}, ok=False)
        self.assertIn("agent_tools_github_cli is boolean", invalid)
        for target in (outside, root / "gh-other/../../independent", root / "t3-custom"):
            with self.subTest(target=target):
                command.symlink_to(target)
                self.run_role("prerequisites", extra_vars={"agent_tools_github_cli": False})
                output = self.run_role("prerequisites", extra_vars={"agent_tools_github_cli": True}, ok=False)
                self.assertIn("instalação independente", output)
                self.assertEqual(command.readlink(), target)
                command.unlink()

    def test_node_preflight_preserves_independent_installation(self):
        command = self.home / ".local/bin/node"
        command.parent.mkdir(parents=True)
        command.write_text("independent")
        self.run_role("prerequisites", extra_vars={"agent_tools_providers": ["codex"]})
        output = self.run_role("prerequisites", ok=False)
        self.assertIn("comando node", output)
        self.assertEqual(command.read_text(), "independent")

    def test_antigravity_installs_node_from_cache_and_checks_t3_path(self):
        manifest = yaml.safe_load((SCRIPTS.parent / "vars/main.yml").read_text())
        packages = yaml.safe_load((ROOT / "roles/agent_base/defaults/main.yml").read_text())
        self.assertIn("libatomic1", packages["agent_base_packages"])
        node = manifest["agent_tools_releases"]["node"]
        entry = f"node-v{node['version']}-linux-x64/bin/node"
        self.assertEqual(node["entrypoint"], entry)
        self.assertIn(entry, node["executables"])
        binary = self.base / "stub"
        binary.write_text(f'#!/bin/sh\n[ "$1" = --version ] || exit 1\necho v{node["version"]}\n')
        binary.chmod(0o700)
        archive = self.base / node["archive"]
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(binary, arcname=entry)
        node["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        node["executables"][entry] = hashlib.sha256(binary.read_bytes()).hexdigest()
        options = {
            "agent_tools_providers": ["antigravity"],
            "agent_tools_cache_dir": str(self.base),
            "agent_tools_releases": {"node": node},
            "agent_tools_name": "{{ agent_tools_selected[1] }}",
        }
        command = self.home / ".local/bin/node"
        command.parent.mkdir(parents=True)
        (self.home / ".local/share/agent-tools/releases").mkdir(parents=True)
        preview = self.run_role("install", extra_vars=options, check=True)
        self.assertIn("Instalaria node", preview)
        self.assertFalse(command.is_symlink())
        output = self.run_role("install", extra_vars=options)
        self.assertNotIn("RUNNING HANDLER", output)
        self.assertTrue(command.is_symlink())
        self.run_role("verify_release", extra_vars=options)
        self.assertIn("changed=0", self.run_role("install", extra_vars=options))
        wrong_path = dict(options, agent_tools_systemd_env={"PATH": str(self.bin_dir)})
        self.run_role("verify_release", extra_vars=wrong_path, ok=False)
        other_node = self.bin_dir / "node"
        other_node.write_text("#!/bin/sh\necho v0.0.1\n")
        other_node.chmod(0o700)
        output = self.run_role("verify_release", extra_vars=wrong_path, ok=False)
        self.assertIn("v0.0.1", output)

    def test_github_cli_from_cache_without_providers_or_service_restart(self):
        manifest = yaml.safe_load((SCRIPTS.parent / "vars/main.yml").read_text())
        gh = manifest["agent_tools_releases"]["gh"]
        entry = f"gh_{gh['version']}_linux_amd64/bin/gh"
        self.assertEqual(gh["entrypoint"], entry)
        self.assertIn(entry, gh["executables"])
        binary = self.base / "stub"
        binary.write_bytes(b"#!/bin/sh\nexit 1\n")
        binary.chmod(0o700)
        archive = self.base / gh["archive"]
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(binary, arcname=entry)
        gh["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        gh["executables"][entry] = hashlib.sha256(binary.read_bytes()).hexdigest()
        options = {
            "agent_tools_github_cli": True,
            "agent_tools_providers": [],
            "agent_tools_cache_dir": str(self.base),
            "agent_tools_releases": {"gh": gh},
            "agent_tools_name": "{{ agent_tools_selected | last }}",
        }
        command = self.home / ".local/bin/gh"
        command.parent.mkdir(parents=True)
        root = self.home / ".local/share/agent-tools"
        (root / "releases").mkdir(parents=True)
        self.assertIn("Instalaria gh", self.run_role("install", extra_vars=options, check=True))
        self.assertFalse(command.is_symlink())

        output = self.run_role("install", extra_vars=options)
        self.assertNotIn("RUNNING HANDLER", output)
        self.assertTrue(command.is_symlink())
        self.assertEqual(command.read_bytes(), binary.read_bytes())
        self.run_role("verify_release", extra_vars=options)
        self.assertRegex(self.run_role("install", extra_vars=options), r"\bchanged=0\b")

        command.write_bytes(b"modified")
        self.assertIn("SHA-256 divergente", self.run_role("verify_release", extra_vars=options, ok=False))
        archive.write_bytes(b"corrupt cache")
        self.assertIn("SHA-256 divergente", self.run_role("install", extra_vars=options, ok=False))
        self.assertEqual(command.read_bytes(), b"modified")

    def test_prerequisites_and_service_reject_external_malformed_and_unsafe_policies_in_both_modes(self):
        # Non-boolean fails in both entry points.
        for entry in ("prerequisites", "service"):
            self.run_role(entry, t3_connect="true", ok=False)

        self.policy_dir.mkdir(mode=0o755)

        # Strict JSON type/duplicate-key and external policy fixtures.
        cases = (
            ("external", json.dumps({"schemaVersion": 1, "organization": "External", "token": "private-policy-secret"})),
            ("bool-int-sub", '{"schemaVersion": true, "organization": "Homelab", "limits": {"connect": 0}}'),
            ("dup-keys", '{"schemaVersion": 1, "organization": "Homelab", "limits": {"connect": true, "connect": false}}'),
            ("malformed", "{not-json private-policy-secret"),
        )
        for name, body in cases:
            self.policy.write_text(body, encoding="utf-8")
            self.policy.chmod(0o644)
            for entry in ("prerequisites", "service"):
                for t3_connect in (True, False):
                    for check in (True, False):
                        with self.subTest(case=name, entry=entry, t3_connect=t3_connect, check=check):
                            output = self.run_role(entry, t3_connect=t3_connect, check=check, diff=check, ok=False)
                            self.assertNotIn("private-policy-secret", output)
                            self.assertNotIn("from_json", output)
                            self.assertNotIn("JSONDecodeError", output)
                            self.assertRegex(output, r"\bchanged=0\b")
                            self.assertEqual(self.policy.read_text(encoding="utf-8"), body)

        # Restrictive policy modes (0o600 readable by owner, 0o000 unreadable non-root) must fail in both modes.
        for mode in (0o600, 0o000):
            if mode == 0o000 and os.geteuid() == 0:
                continue
            self.policy.write_text(ROLE_POLICY_COMPACT + "\n", encoding="utf-8")
            self.policy.chmod(mode)
            try:
                for entry in ("prerequisites", "service"):
                    for t3_connect in (True, False):
                        with self.subTest(mode=oct(mode), entry=entry, t3_connect=t3_connect):
                            output = self.run_role(entry, t3_connect=t3_connect, ok=False)
                            self.assertNotIn("from_json", output)
                            self.assertRegex(output, r"\bchanged=0\b")
                            self.assertEqual(self.policy.stat().st_mode & 0o777, mode)
            finally:
                self.policy.chmod(0o644)

        # Directory placed at policy.json must fail and NEVER be removed recursively.
        self.policy.unlink()
        self.policy.mkdir(mode=0o755)
        sentinel = self.policy / "keep-me"
        sentinel.write_text("important", encoding="utf-8")
        for entry in ("prerequisites", "service"):
            for t3_connect in (True, False):
                self.run_role(entry, t3_connect=t3_connect, ok=False)
        self.assertTrue(sentinel.is_file())
        sentinel.unlink()
        self.policy.rmdir()

        # Broken symlink and FIFO fail cleanly.
        self.policy.symlink_to(self.policy_dir / "missing.json")
        for entry in ("prerequisites", "service"):
            for t3_connect in (True, False):
                self.run_role(entry, t3_connect=t3_connect, ok=False)
        self.policy.unlink()

        os.mkfifo(self.policy)
        for entry in ("prerequisites", "service"):
            for t3_connect in (True, False):
                self.run_role(entry, t3_connect=t3_connect, ok=False)
        self.policy.unlink()

        # Group/world-writable policy directory and writable ancestor above it are rejected.
        for target_dir in (self.policy_dir, self.etc_root):
            target_dir.chmod(0o775)
            try:
                for entry in ("prerequisites", "service"):
                    for t3_connect in (True, False):
                        with self.subTest(writable=target_dir.name, entry=entry, t3_connect=t3_connect):
                            self.run_role(entry, t3_connect=t3_connect, ok=False)
            finally:
                target_dir.chmod(0o755)

        # Symlinked parent directory is rejected.
        link_parent = self.base / "link-etc"
        link_parent.symlink_to(self.policy_dir)
        for entry in ("prerequisites", "service"):
            for t3_connect in (True, False):
                self.run_role(entry, policy_path=link_parent / "policy.json", t3_connect=t3_connect, ok=False)

    def test_service_standalone_lifecycle_preview_legacy_cleanup_and_interrupted_restart_recovery(self):
        # 1. Start from legacy blocking policy (upgrade path -> default t3_connect=true).
        self.policy_dir.mkdir(mode=0o755)
        self.policy.write_text(json.dumps(ROLE_POLICY, indent=4) + "\n", encoding="utf-8")
        self.policy.chmod(0o644)
        self.active_state_file.write_text("active\n", encoding="utf-8")
        self.main_pid_file.write_text("123\n", encoding="utf-8")

        runtime_disabled = self.base / "runtime-disabled.json"
        runtime_enabled = self.base / "runtime-enabled.json"
        self.write_runtime(
            runtime_disabled,
            pid=123,
            managed_policy={"source": str(self.policy), "fingerprint": ROLE_POLICY_FP},
        )
        self.write_runtime(runtime_enabled, pid=123, managed_policy=None)
        self.runtime_file.write_text(runtime_disabled.read_text(encoding="utf-8"), encoding="utf-8")

        # Standalone service --check --diff plans removal without mutating disk.
        preview = self.run_role("service", t3_connect=True, check=True, diff=True)
        self.assertRegex(preview, r"\bchanged=[1-9]\d*\b")
        self.assertTrue(self.policy.is_file())
        self.assertFalse(self.actions.exists())

        # Apply removes legacy policy and restarts service; rerun converges to changed=0.
        self.run_role("service", t3_connect=True, on_restart_runtime=runtime_enabled)
        self.assertFalse(self.policy.exists())
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart"])
        converged = self.run_role("service", t3_connect=True)
        self.assertRegex(converged, r"\bchanged=0\b")

        # 2. Interrupted upgrade recovery: file absent, but running server still holds old blocking policy.
        self.runtime_file.write_text(runtime_disabled.read_text(encoding="utf-8"), encoding="utf-8")
        drift_preview = self.run_role("service", t3_connect=True, check=True)
        self.assertRegex(drift_preview, r"\bchanged=1\b")
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart"])

        self.run_role("service", t3_connect=True, on_restart_runtime=runtime_enabled)
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart", "restart"])
        self.assertRegex(self.run_role("service", t3_connect=True), r"\bchanged=0\b")

        # 3. Toggle true -> false (opt-out): writes policy, restarts, converges to changed=0.
        opt_out_preview = self.run_role("service", t3_connect=False, check=True, diff=True)
        self.assertRegex(opt_out_preview, r"\bchanged=1\b")
        self.assertFalse(self.policy.exists())

        self.run_role("service", t3_connect=False, on_restart_runtime=runtime_disabled)
        self.assertTrue(self.policy.is_file())
        self.assertEqual(json.loads(self.policy.read_text(encoding="utf-8")), ROLE_POLICY)
        self.assertEqual(self.policy.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart"] * 3)
        self.assertRegex(self.run_role("service", t3_connect=False), r"\bchanged=0\b")

        # 4. Interrupted opt-out recovery: policy already on disk, but running server still has Connect enabled.
        self.write_runtime(
            self.runtime_file,
            pid=123,
            managed_policy=None,
            connect_tunnel={"pid": 456, "hostname": "env.example.invalid", "unreachable": False},
        )
        self.run_role("service", t3_connect=False, on_restart_runtime=runtime_disabled)
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart"] * 4)
        self.assertRegex(self.run_role("service", t3_connect=False), r"\bchanged=0\b")

        # 5. Toggle false -> true again: cleans up and converges to changed=0.
        self.run_role("service", t3_connect=True, on_restart_runtime=runtime_enabled)
        self.assertFalse(self.policy.exists())
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart"] * 5)
        self.assertRegex(self.run_role("service", t3_connect=True), r"\bchanged=0\b")

        # 6. Delayed startup publication under service.yml: active service publishes server-runtime.json
        #    shortly after start -> no spurious restart and changed=0.
        self.runtime_file.unlink()
        delayed_calls = self.base / "delayed-calls"
        delayed_calls.write_text("0\n", encoding="utf-8")
        self.fake_systemctl.write_text(
            "#!/bin/sh\n"
            "set -eu\n"
            'case " $* " in\n'
            '  *" --property=NeedDaemonReload "*) echo no ;;\n'
            '  *" --property=ActiveState --property=MainPID "*)\n'
            f'    n=$(( $(cat "{delayed_calls}") + 1 ))\n'
            f'    echo "$n" > "{delayed_calls}"\n'
            f'    if [ "$n" -eq 2 ]; then cp "{runtime_enabled}" "$RUNTIME_FILE"; fi\n'
            '    printf "ActiveState=%s\\nMainPID=%s\\n" "$(cat "$ACTIVE_STATE_FILE")" "$(cat "$MAIN_PID_FILE")" ;;\n'
            '  *" show "*)\n'
            '    printf "LoadState=loaded\\nActiveState=%s\\nUnitFileState=enabled\\n" "$(cat "$ACTIVE_STATE_FILE")" ;;\n'
            '  *" is-enabled "*) echo enabled ;;\n'
            '  *" restart "*) echo restart >> "$ACTIONS" ;;\n'
            '  *" start "*) echo start >> "$ACTIONS" ;;\n'
            '  *" daemon-reload "*) : ;;\n'
            '  *) exit 1 ;;\n'
            "esac\n",
            encoding="utf-8",
        )
        self.fake_systemctl.chmod(0o700)
        delayed_out = self.run_role("service", t3_connect=True)
        self.assertRegex(delayed_out, r"\bchanged=0\b")
        self.assertEqual(self.actions.read_text(encoding="utf-8").splitlines(), ["restart"] * 5)
        self.assertGreaterEqual(int(delayed_calls.read_text(encoding="utf-8").strip()), 2)

    def test_agents_playbook_runs_policy_preflight_before_agent_base(self):
        plays = yaml.safe_load((ROOT / "playbooks/agents.yml").read_text(encoding="utf-8"))
        agents_play = plays[-1]
        pre_tasks = agents_play.get("pre_tasks", [])
        self.assertTrue(
            any(
                task.get("ansible.builtin.import_role") == {"name": "agent_tools", "tasks_from": "prerequisites"}
                for task in pre_tasks
            ),
            pre_tasks,
        )
        self.assertEqual(agents_play["roles"][0], "agent_base")


if __name__ == "__main__":
    unittest.main()
