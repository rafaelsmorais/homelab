"""Test the launcher and optional Chromium setup with fake artifacts."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
HERMES = ROOT / "roles/hermes"


class Hermes(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / "hermes privado"
        self.release = self.root / "revisão fictícia"
        self.bin = self.base / "bin local"
        self.inventory = self.base / "inventory.yml"
        self.inventory.write_text("all:\n  hosts:\n    localhost:\n")

    def run_playbook(self, tasks, *, variables, environment=None, check=False, ok=True):
        playbook = self.base / "test.yml"
        playbook.write_text(yaml.safe_dump([
            dict(
                hosts="localhost", connection="local", gather_facts=False,
                vars=dict(ansible_python_interpreter=sys.executable,
                          ansible_remote_tmp=str(self.base / "ansible-remoto"),
                          _hermes_root=str(self.root), **variables),
                environment=environment or {},
                tasks=tasks,
            )
        ]))
        command = [Path(sys.executable).with_name("ansible-playbook"), "-i", self.inventory]
        if check:
            command.append("--check")
        result = subprocess.run(
            [*command, playbook],
            cwd=ROOT, env=dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"),
                               ANSIBLE_HOME=str(self.base / "ansible")),
            capture_output=True, text=True, timeout=25,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, output)
        return output

    def test_launcher_repassa_argumentos_e_configura_o_ambiente(self):
        source = self.release / "source"
        python = source / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        (source / "hermes").write_text(
            "import json, os, sys\n"
            "print(json.dumps([sys.argv[1:], sys.flags.isolated, os.environ['HERMES_HOME'],\n"
            "    os.environ['HERMES_DISABLE_LAZY_INSTALLS'], os.environ['PATH'],\n"
            "    os.environ.get('HERMES_MANAGED_DIR')]))\n"
        )
        launcher = self.root / "hermes"
        tasks = [{"ansible.builtin.template": {
            "src": str(HERMES / "templates/hermes.sh.j2"), "dest": str(launcher), "mode": "0700",
        }}]
        path = "/usr/bin:/bin"

        for chromium, overrides in (
            (False, {}),
            (True, {"HERMES_HOME": str(self.base / "perfil próprio"),
                    "HERMES_MANAGED_DIR": str(self.base / "configuração própria")}),
        ):
            with self.subTest(chromium=chromium):
                self.run_playbook(tasks, variables=dict(
                    _hermes_release=str(self.release), _hermes_bin=str(self.bin), hermes_chromium=chromium,
                ))
                arguments = ["--profile", "dois espaços aqui", "a;b"]
                result = subprocess.run(
                    [launcher, *arguments], env=dict(PATH=path, **overrides), check=True,
                    capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(json.loads(result.stdout), [
                    arguments, 1, overrides.get("HERMES_HOME", str(self.root / "profile")),
                    "1", f"{self.bin}:{path}", overrides.get("HERMES_MANAGED_DIR"),
                ])

    def test_chromium_preve_instalacao_apenas_se_faltar_pacote(self):
        fake = self.base / "dpkg-query"
        fake.write_text(
            '#!/bin/sh\n'
            'test "$1" = "--show" && test "$2" = \'--showformat=${db:Status-Status}\\n\' || exit 9\n'
            'shift 2\n'
            'test "$*" = "chromium chromium-sandbox pacote-ficticio" || exit 9\n'
            'cat "${0%/*}/status"\n'
            'exit "$DPKG_RC"\n'
        )
        fake.chmod(0o700)
        browser = self.root / "browser"
        browser.mkdir(parents=True, mode=0o700)
        config = browser / "config.yaml"
        config.write_text("browser: {headed: false}\n")
        config.chmod(0o600)
        tasks = [{"ansible.builtin.import_tasks": str(HERMES / "tasks/chromium.yml")}]
        variables = dict(
            _hermes_chromium_packages=["chromium", "chromium-sandbox", "pacote-ficticio"],
            _hermes_browser_config=config.read_text(),
        )

        for rc, count, changes in ((0, 3, 0), (1, 2, 1)):
            with self.subTest(rc=rc, instalados=count):
                (self.base / "status").write_text("installed\n" * count)
                output = self.run_playbook(
                    tasks, variables=variables, check=True,
                    environment=dict(PATH=f"{self.base}:/usr/bin:/bin", DPKG_RC=str(rc)),
                )
                self.assertRegex(output, rf"\bchanged={changes}\b")

    def test_webapp_preview_does_not_create_policy_or_start_service(self):
        home = self.base / "agent home"
        root = home / ".local/share/hermes-ansible"
        unit_dir = home / ".config/systemd/user"
        variables = dict(
            ansible_facts={"user_dir": str(home), "user_uid": os.getuid()},
            hermes_chromium=True,
            hermes_webapp=True,
            hermes_webapp_public_url="https://agent.example.invalid",
            _hermes_webapp_unit_link={"stat": {"exists": False}},
            _hermes_launcher_install={"changed": True},
        )
        tasks = [
            {"ansible.builtin.file": {"path": str(root), "state": "directory", "mode": "0700"}},
            {"ansible.builtin.include_role": {"name": "hermes", "tasks_from": "webapp"}},
        ]
        output = self.run_playbook(tasks, variables=variables, check=True)
        self.assertIn("Publish Webapp policy", output)
        self.assertIn("Link the role-owned unit", output)
        self.assertRegex(output, r"\bchanged=[1-9]\d*\b")
        self.assertFalse(root.exists())
        self.assertFalse(unit_dir.exists())

    def test_webapp_restarts_once_per_policy_change(self):
        home = self.base / "agent home"
        (home / ".local/share/hermes-ansible").mkdir(parents=True)
        systemctl = self.base / "systemctl"
        systemctl.write_text(
            '#!/bin/sh\n'
            'case " $* " in\n'
            '  *" show "*) printf "LoadState=loaded\\nActiveState=active\\nUnitFileState=enabled\\n" ;;\n'
            '  *" is-enabled "*) echo enabled ;;\n'
            '  *" restart "*) test "$FAIL_RESTART" != yes || exit 1; echo restart >> "$ACTIONS" ;;\n'
            '  *" daemon-reload "*) : ;;\n'
            '  *) exit 1 ;;\n'
            'esac\n'
        )
        systemctl.chmod(0o700)
        actions = self.base / "actions"
        variables = dict(
            ansible_facts={"user_dir": str(home), "user_uid": 99999999},
            hermes_chromium=True, hermes_webapp=True,
            hermes_webapp_public_url="https://agent.example.invalid",
            _hermes_webapp_unit_link={"stat": {"exists": False}},
            _hermes_launcher_install={"changed": False},
        )
        tasks = [{"ansible.builtin.include_role": {"name": "hermes", "tasks_from": "webapp"}}]
        environment = dict(PATH=f"{self.base}:/usr/bin:/bin", ACTIONS=str(actions))
        self.run_playbook(tasks, variables=variables, environment=environment)
        self.assertEqual(actions.read_text().splitlines(), ["restart"])
        replay = self.run_playbook(tasks, variables=variables, environment=environment)
        self.assertRegex(replay, r"\bchanged=0\b")
        variables["hermes_webapp_public_url"] = "https://new.example.invalid"
        self.run_playbook(tasks, variables=variables, environment=environment)
        self.assertEqual(actions.read_text().splitlines(), ["restart", "restart"])

        # A connector-only change leaves the policy digest untouched. Recovery
        # must retry a failed restart, clear the marker, then remain idle.
        variables["hermes_mobile_connector"] = True
        pending = home / ".local/share/hermes-ansible/mobile-restart-pending"
        pending.touch()
        self.run_playbook(tasks, variables=variables, environment=environment, check=True)
        self.assertTrue(pending.exists())
        self.run_playbook(
            tasks, variables=variables, environment=dict(environment, FAIL_RESTART="yes"), ok=False,
        )
        self.assertTrue(pending.exists())
        self.run_playbook(tasks, variables=variables, environment=environment)
        self.assertFalse(pending.exists())
        replay = self.run_playbook(tasks, variables=variables, environment=environment)
        self.assertRegex(replay, r"\bchanged=0\b")
        self.assertEqual(actions.read_text().splitlines(), ["restart"] * 3)

    def test_deselection_removes_only_the_owned_links_even_after_partial_setup(self):
        home = self.base / "agent home"
        unit = "hermes-webapp.service"
        managed = home / ".local/share/hermes-ansible" / unit
        link = home / ".config/systemd/user" / unit
        wanted = link.parent / "default.target.wants" / unit
        managed.parent.mkdir(parents=True)
        wanted.parent.mkdir(parents=True)
        log = self.base / "actions"
        systemctl = self.base / "systemctl"
        systemctl.write_text(
            '#!/bin/sh\n'
            'case " $* " in\n'
            '  *" --property=FragmentPath "*) if [ "$STATE" != broken ]; then echo "$UNIT_PATH"; fi ;;\n'
            '  *" show "*) printf "LoadState=loaded\\nActiveState=active\\nUnitFileState=%s\\n" "$STATE" ;;\n'
            '  *" is-enabled "*) echo "$STATE"; test "$STATE" = enabled ;;\n'
            '  *" stop "*) echo stop >> "$ACTIONS" ;;\n'
            '  *" disable "*) echo disable >> "$ACTIONS" ;;\n'
            '  *" daemon-reload "*) : ;;\n'
            '  *) exit 1 ;;\n'
            'esac\n'
        )
        systemctl.chmod(0o700)
        variables = dict(
            ansible_facts={"user_dir": str(home), "user_uid": 99999999},
            hermes_enabled=False, hermes_webapp=False,
        )
        tasks = [{"ansible.builtin.include_role": {"name": "hermes"}}]
        for state in ("linked", "enabled", "broken", "still-loaded", "independent"):
            with self.subTest(state=state):
                log.write_text("")
                if state == "independent":
                    link.write_text("independent")
                else:
                    if state not in ("broken", "still-loaded"):
                        managed.write_text("managed")
                    else:
                        managed.unlink(missing_ok=True)
                    link.symlink_to(managed)
                    if state != "linked":
                        wanted.symlink_to(managed)
                environment = dict(PATH=f"{self.base}:/usr/bin:/bin", ACTIONS=str(log), STATE=state, UNIT_PATH=str(link))
                self.run_playbook(tasks, variables=variables, environment=environment)
                if state == "independent":
                    self.assertEqual(link.read_text(), "independent")
                    self.assertFalse(log.read_text())
                else:
                    self.assertFalse(link.is_symlink())
                    self.assertFalse(wanted.is_symlink())
                    self.assertEqual("stop" in log.read_text(), state != "broken")
                    if state not in ("broken", "still-loaded"):
                        self.assertEqual(managed.read_text(), "managed")
                link.unlink(missing_ok=True)
                wanted.unlink(missing_ok=True)

    def test_controller_bundle_must_be_regular_and_match_before_transfer(self):
        archive = self.base / "private local file.tar.gz"
        archive.write_bytes(b"fixture")
        link = self.base / "symlink"
        link.symlink_to(archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        tasks = [{"ansible.builtin.include_role": {"name": "hermes", "tasks_from": "check-bundle"}}]
        for path, checksum, ok in (
            (archive, digest, True), (self.base / "missing", digest, False),
            (self.base, digest, False), (archive, "f" * 64, False), (link, digest, False),
        ):
            with self.subTest(path=path, checksum=checksum):
                output = self.run_playbook(
                    tasks, check=True, ok=ok, variables={
                        "hermes_webapp_bundle_file": str(path), "hermes_webapp_bundle_sha256": checksum,
                    },
                )
                if not ok:
                    self.assertIn("Check the local Webapp bundle file", output)
                self.assertNotIn("private local file", output)

    def test_independent_unit_is_preserved_before_installation(self):
        home = self.base / "agent home"
        unit = home / ".config/systemd/user/hermes-webapp.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("independent")
        output = self.run_playbook(
            [{"ansible.builtin.include_role": {"name": "hermes"}}],
            variables={"ansible_facts": {"user_dir": str(home)}, "hermes_webapp": True, "hermes_enabled": True},
            ok=False, check=True,
        )
        self.assertIn("independent unit", output)
        self.assertNotIn("Install the pinned Hermes release", output)
        self.assertEqual(unit.read_text(), "independent")

    def test_webapp_launcher_respects_profile_and_policy_selection(self):
        source = self.release / "source"
        python = source / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        (source / "hermes").write_text(
            "import json, os\n"
            "print(json.dumps([os.getenv('HERMES_MANAGED_DIR'), os.getenv('HERMES_WEBAPP_DIST')]))\n"
        )
        launcher = self.root / "hermes"
        policy = self.root / "webapp-policy"
        bundle = self.root / "dist"
        unit = self.base / "unit dir/hermes-webapp.service"
        unit.parent.mkdir()
        unit.symlink_to(self.root / unit.name)
        tasks = [{"ansible.builtin.template": {
            "src": str(HERMES / "templates/hermes.sh.j2"), "dest": str(launcher), "mode": "0700",
        }}]
        for chromium in (True, False):
            self.run_playbook(tasks, variables=dict(
                _hermes_release=str(self.release), _hermes_bin=str(self.bin),
                hermes_webapp=True, hermes_chromium=chromium,
                _hermes_webapp_dist=str(bundle), _hermes_webapp_policy_dir=str(policy),
                _hermes_webapp_unit=unit.name, _hermes_webapp_unit_dir=str(unit.parent),
            ))
            fallback = str(self.root / "browser") if chromium else None
            for overrides, expected in (
                ({}, [str(policy), str(bundle)]),
                ({"HERMES_HOME": str(self.base / "other")}, [fallback, None]),
                ({"HERMES_MANAGED_DIR": "/example/override"}, ["/example/override", str(bundle)]),
            ):
                result = subprocess.check_output(
                    [launcher], env=dict(PATH="/usr/bin:/bin", **overrides), text=True, timeout=5,
                )
                self.assertEqual(json.loads(result), expected)
            unit.unlink()
            result = subprocess.check_output([launcher], env={"PATH": "/usr/bin:/bin"}, text=True, timeout=5)
            self.assertEqual(json.loads(result), [fallback, str(bundle)])
            unit.symlink_to(self.root / unit.name)

    def test_mobile_connector_preview_with_no_runtime_writes_nothing(self):
        home = self.base / "agent home"
        tasks = [{"ansible.builtin.include_role": {"name": "hermes", "tasks_from": "mobile-connector"}}]
        output = self.run_playbook(
            tasks, check=True,
            variables={
                "ansible_facts": {"user_dir": str(home)},
                "hermes_mobile_connector": True,
                "_hermes_mobile_mode": "preview",
            },
        )
        self.assertIn("Would reconcile the pinned Mobile connector", output)
        self.assertFalse(home.exists())

    def test_mobile_connector_failure_hides_profile_and_cli_output(self):
        source = self.release / "source"
        executable = source / ".venv/bin/python"
        executable.parent.mkdir(parents=True)
        (source / "install-stamp.json").write_text("{}")
        called = self.base / "called"
        executable.write_text(
            '#!/bin/sh\n'
            'touch "$CALLED"\n'
            'echo private-fixture-output\n'
            'echo private-fixture-error >&2\n'
            'exit 1\n'
        )
        executable.chmod(0o700)
        tasks = [{
            "ansible.builtin.include_role": {"name": "hermes", "tasks_from": "mobile-connector"},
            "vars": {"_hermes_release": str(self.release), "_hermes_mobile_mode": "verify"},
        }]
        output = self.run_playbook(
            tasks, variables={"ansible_facts": {"user_dir": str(self.base / "agent")}},
            environment={"CALLED": str(called)}, ok=False,
        )
        self.assertTrue(called.is_file())
        self.assertIn("pending gateway restart", output)
        self.assertNotIn("private-fixture", output)
