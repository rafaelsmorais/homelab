"""Exercita o launcher e a decisão do Chromium com artefatos fictícios."""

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

    def run_playbook(self, tasks, *, variables, environment=None, check=False):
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
        self.assertEqual(result.returncode, 0, output)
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
