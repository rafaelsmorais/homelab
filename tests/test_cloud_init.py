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
CONFIDENCIAL = "DADO_CONFIDENCIAL_FICTICIO"
MENSAGEM = "Confira cloud-init status --long no console do clone antes de prosseguir."


class CloudInit(unittest.TestCase):
    def run_status(self, rc, report, ok, *, check=True):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "report").write_text(report if isinstance(report, str) else json.dumps(report))
            (base / "stderr").write_text(f"{CONFIDENCIAL} no stderr\n")
            fake = base / "cloud-init"
            fake.write_text(
                '#!/bin/sh\n'
                'test "$*" = "status --wait --format json" || exit 1\n'
                'cat "${0%/*}/report"\n'
                'cat "${0%/*}/stderr" >&2\n'
                'exit "$RESULT"\n'
            )
            fake.chmod(0o700)
            inventory = base / "inventory.yml"
            inventory.write_text("all:\n  hosts:\n    localhost:\n")
            playbook = [
                dict(
                    hosts="localhost", connection="local", gather_facts=False,
                    vars=dict(ansible_python_interpreter=sys.executable,
                              ansible_remote_tmp=str(base / "ansible-remoto")),
                    environment=dict(RESULT=str(rc), PATH=f"{base}:/usr/bin:/bin"),
                    tasks=[{"ansible.builtin.import_tasks": str(ROOT / "roles/agent_base/tasks/cloud_init.yml")}],
                )
            ]
            harness = base / "test.yml"
            harness.write_text(yaml.safe_dump(playbook))
            command = [Path(sys.executable).with_name("ansible-playbook"), "-i", inventory]
            if check:
                command.append("--check")
            result = subprocess.run(
                [*command, harness],
                cwd=ROOT, env=dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"),
                                   ANSIBLE_HOME=str(base / "ansible")),
                capture_output=True, text=True, timeout=25,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, output)
        self.assertNotIn(CONFIDENCIAL, output)
        if not ok:
            self.assertIn(MENSAGEM, output)
            self.assertNotIn("from_json", output)
            self.assertNotIn("Traceback", output)

    def test_reconhece_boot_limpo_e_aviso_de_ciuser(self):
        self.run_status(0, dict(status="done", errors=[], recoverable_errors={}), True, check=False)
        self.run_status(2, dict(status="done", errors=[], recoverable_errors={"DEPRECATED": [CIUSER, CIUSER]}), True)

    def test_saida_invalida_e_status_nao_suportado_nao_expoem_dados(self):
        for rc, report in (
            (1, f"falha de execução: {CONFIDENCIAL}"),
            (0, f'{{"status": "{CONFIDENCIAL}"'),
            (0, ""),
            (0, f'{{"status": "done", "detail": "{CONFIDENCIAL}", "sample": NaN}}'),
            (0, [CONFIDENCIAL]),
            (0, dict(status="disabled", detail=CONFIDENCIAL)),
            (2, dict(status="done", recoverable_errors={"DEPRECATED": CONFIDENCIAL})),
        ):
            with self.subTest(rc=rc, report=report):
                self.run_status(rc, report, False)

    def test_falhas_e_avisos_desconhecidos_bloqueiam(self):
        for rc, report in (
            (0, dict(status="done", errors=[CONFIDENCIAL])),
            (2, dict(status="done", errors=[], recoverable_errors={"DEPRECATED": [CIUSER, "outro campo"]})),
            (2, dict(status="done", errors=[], recoverable_errors={"WARNING": ["rede indisponível"]})),
            (2, dict(status="done", errors=[], recoverable_errors={})),
        ):
            with self.subTest(rc=rc, report=report):
                self.run_status(rc, report, False)
