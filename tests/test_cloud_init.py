"""Exercita a tarefa de leitura com um cloud-init fictício no controlador."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CIUSER = "'user' of type string is deprecated in 22.2 and scheduled to be removed in 27.2. Use 'users' list instead."


class CloudInit(unittest.TestCase):
    def run_status(self, rc, report, ok):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            fake = base / "cloud-init"
            fake.write_text(
                '#!/bin/sh\n'
                'test "$*" = "status --wait --format json" || exit 1\n'
                'printf "%s" "$REPORT"\n'
                'exit "$RESULT"\n'
            )
            fake.chmod(0o700)
            playbook = [
                dict(
                    hosts="localhost", connection="local", gather_facts=False,
                    environment=dict(REPORT=json.dumps(report), RESULT=str(rc),
                                     PATH=f"{base}:/usr/bin:/bin"),
                    tasks=[{"ansible.builtin.import_tasks": str(ROOT / "roles/agent_base/tasks/cloud_init.yml")}],
                )
            ]
            harness = base / "test.yml"
            harness.write_text(yaml.safe_dump(playbook))
            result = subprocess.run(
                [Path(sys.executable).with_name("ansible-playbook"), "-i", "inventory/example.yml",
                 "--check", harness],
                cwd=ROOT, env=dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible.cfg")),
                capture_output=True, text=True, timeout=25,
            )
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)

    def test_reconhece_boot_limpo_e_aviso_de_ciuser(self):
        self.run_status(0, dict(status="done", errors=[], recoverable_errors={}), True)
        self.run_status(2, dict(status="done", errors=[], recoverable_errors={"DEPRECATED": [CIUSER, CIUSER]}), True)

    def test_falhas_e_avisos_desconhecidos_bloqueiam(self):
        for rc, report in (
            (1, dict(status="error", errors=["falha"])),
            (2, dict(status="done", errors=[], recoverable_errors={"DEPRECATED": [CIUSER, "outro campo"]})),
            (2, dict(status="done", errors=[], recoverable_errors={"WARNING": ["rede indisponível"]})),
            (2, dict(status="done", errors=[], recoverable_errors={})),
            (0, dict(status="disabled", errors=[])),
        ):
            with self.subTest(rc=rc, report=report):
                self.run_status(rc, report, False)
