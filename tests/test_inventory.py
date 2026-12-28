"""Exercita os playbooks pelo Ansible sem consultar hosts ou o inventário local."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "inventory/example.yml"
PLAY = Path(sys.executable).with_name("ansible-playbook")


class Inventario(unittest.TestCase):
    def setUp(self):
        self.lab = yaml.safe_load(EXAMPLE.read_text(encoding="utf8"))
        self.groups = self.lab["all"]["children"]
        self.agents = self.groups["agents"]["hosts"]
        self.services = self.groups["services"]["hosts"]
        self.target = self.agents["lab-agents"]
        self.other = self.services["lab-services"]

    def execute(self, *args, play="validate", ok=True):
        with tempfile.TemporaryDirectory() as tmp:
            inv = Path(tmp) / "hosts.yml"
            inv.write_text(yaml.safe_dump(self.lab))
            env = dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"), ANSIBLE_NOCOLOR="1")
            env.pop("PVE_API_TOKEN", None)
            result = subprocess.run(
                [PLAY, "-i", inv, f"playbooks/{play}.yml", *args],
                cwd=ROOT, env=env, text=True, capture_output=True, timeout=30,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, output)
        self.assertNotIn("UNREACHABLE!", output)
        return output

    def test_copia_local_preserva_edicao(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            shutil.copy(ROOT / "Makefile", work)
            (work / "inventory").mkdir()
            shutil.copy(EXAMPLE, work / "inventory")
            subprocess.run(["make", "init"], cwd=work, capture_output=True, check=True)
            local = work / "local/hosts.yml"
            self.assertEqual(local.read_bytes(), EXAMPLE.read_bytes())
            self.assertEqual(local.stat().st_mode & 0o077, 0)
            local.write_text("# editado")
            subprocess.run(["make", "init"], cwd=work, capture_output=True, check=True)
            self.assertEqual(local.read_text(), "# editado")

    def test_aceita_nomes_recursos_e_tamanhos_diferentes(self):
        self.agents["workbench"] = self.agents.pop("lab-agents")
        self.target.update(vm_memory_mib=1024, ansible_user="builder", agent_tools_providers=[])
        self.lab["all"]["vars"]["capacity_other_mib"] = 512
        self.assertIn("saldo 2048", self.execute())

    def test_aceita_somente_agentes_mas_recusa_provisionar_grupo_ausente(self):
        del self.groups["services"]
        self.assertIn("saldo 3072", self.execute())
        self.assertIn("Recusar uma solicitação", self.execute("-e", "lab_target=services", ok=False))

    def test_exige_que_agente_e_servicos_sejam_vms_distintas(self):
        self.services["lab-agents"] = {}
        self.assertIn("separação dos grupos", self.execute(ok=False))

    def test_recusa_id_de_template_ou_da_outra_vm(self):
        for vmid in (self.other["vm_id"], self.lab["all"]["vars"]["pve_template_id"]):
            with self.subTest(vmid=vmid):
                self.target["vm_id"] = vmid
                self.execute(ok=False)

    def test_recusa_destino_ssh_compartilhado(self):
        self.other["ansible_host"] = self.target["ansible_host"]
        self.assertIn("Impedir colisões", self.execute(ok=False))

    def test_recusa_orcamento_insuficiente(self):
        self.lab["all"]["vars"]["capacity_other_mib"] = 1025
        self.assertIn("orçamento declarado", self.execute(ok=False))

    def test_recusa_booleana_como_string(self):
        self.target["pve_isolation_confirmed"] = "false"
        self.assertIn("identidade e os recursos", self.execute(ok=False))

    def test_exemplo_nunca_contata_api(self):
        result = self.execute("--check", play="provision", ok=False)
        self.assertIn("Exigir um destino explícito", result)
        self.assertNotIn("Provisionar a VM pelo Proxmox", result)

    def test_inventario_invalido_aborta_antes_da_api(self):
        self.target["vm_id"] = self.other["vm_id"]
        self.assertNotIn("Exigir um destino explícito", self.execute("--check", play="provision", ok=False))

    def test_grupo_services_e_somente_infraestrutura(self):
        for play in ("agents", "verify"):
            with self.subTest(play=play):
                hosts = self.execute("--list-hosts", play=play)
                self.assertIn("lab-agents", hosts)
                self.assertNotIn("lab-services", hosts)
        hosts = self.execute("--list-hosts", "-e", "lab_target=services", play="provision")
        self.assertIn("lab-services", hosts)
        self.assertNotIn("lab-agents", hosts)
        provision = yaml.safe_load((ROOT / "playbooks/provision.yml").read_text())[-1]
        self.assertEqual(provision["connection"], "local")
        self.assertEqual(provision["roles"], ["proxmox_vm"])
        self.assertFalse(provision["gather_facts"])

    def test_exemplo_impede_ssh_antes_do_setup(self):
        result = self.execute("--check", play="agents", ok=False)
        self.assertIn("Confirmar o alvo", result)
        self.assertNotIn("Obter os fatos", result)


if __name__ == "__main__":
    unittest.main()
