"""Run the playbooks locally through Ansible using only test inventories."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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
            # Prevent make check from passing the operator's inventory to this test.
            env = {k: v for k, v in os.environ.items()
                   if k not in {"MAKEFLAGS", "MAKEOVERRIDES", "MFLAGS", "INVENTORY", "PVE_API_TOKEN"}}
            subprocess.run(["make", "init"], cwd=work, env=env, capture_output=True, check=True)
            local = work / "local/hosts.yml"
            self.assertEqual(local.read_bytes(), EXAMPLE.read_bytes())
            self.assertEqual(local.stat().st_mode & 0o077, 0)
            local.write_text("# editado")
            subprocess.run(["make", "init"], cwd=work, env=env, capture_output=True, check=True)
            self.assertEqual(local.read_text(), "# editado")
            private = work / "local/outro ambiente/hosts.yml"
            cmd = ["make", f"INVENTORY={private}", "init"]
            subprocess.run(cmd, cwd=work, env=env, capture_output=True, check=True)
            self.assertEqual(private.read_bytes(), EXAMPLE.read_bytes())
            self.assertEqual(private.stat().st_mode & 0o077, 0)
            self.assertEqual(local.read_text(), "# editado")
            private.unlink()
            private.symlink_to(private.parent / "ausente")
            subprocess.run(cmd, cwd=work, env=env, capture_output=True, check=True)
            self.assertTrue(private.is_symlink())
            self.assertFalse(private.exists())

    def test_aceita_nomes_recursos_e_tamanhos_diferentes(self):
        self.agents["workbench"] = self.agents.pop("lab-agents")
        self.target.update(vm_memory_mib=1024, ansible_user="builder", agent_tools_providers=[])
        self.lab["all"]["vars"]["capacity_other_mib"] = 512
        self.assertIn("saldo 2048", self.execute())

    def test_aceita_somente_agentes_mas_recusa_provisionar_grupo_ausente(self):
        del self.groups["services"]
        self.assertIn("saldo 3072", self.execute())
        self.assertIn("Recusar uma solicitação", self.execute("-e", "lab_target=services", ok=False))
        self.assertIn("Recusar uma solicitação", self.execute(
            "--limit", "lab-agents", "-e", "lab_target=services", play="provision", ok=False,
        ))

    def test_recusa_padrao_de_hosts_como_grupo_de_provisionamento(self):
        self.assertIn("Recusar uma solicitação", self.execute("-e", "lab_target=all", play="provision", ok=False))

    def test_exige_que_agente_e_servicos_sejam_vms_distintas(self):
        self.services["lab-agents"] = {}
        self.assertIn("separação dos grupos", self.execute(ok=False))

    def test_recusa_id_de_template_ou_da_outra_vm(self):
        for vmid in (self.other["vm_id"], self.lab["all"]["vars"]["pve_template_id"]):
            with self.subTest(vmid=vmid):
                self.target["vm_id"] = vmid
                self.execute(ok=False)

    def test_recusa_destino_ssh_compartilhado(self):
        self.other.update(ansible_host=self.target["ansible_host"].upper(), ansible_port="22")
        self.assertIn("Impedir colisões", self.execute(ok=False))

    def test_aceita_redirecionamentos_ssh_com_portas_distintas(self):
        self.other.update(ansible_host=self.target["ansible_host"].upper(), ansible_port=2222)
        self.assertIn("saldo 1024", self.execute())

    def test_recusa_portas_ssh_invalidas(self):
        for port in (0, 65536, True, 22.5, "ssh", None):
            with self.subTest(port=port):
                self.other["ansible_port"] = port
                self.assertIn("vm.ansible_port", self.execute(ok=False))

    def test_recusa_portas_invalidas_na_url_da_api(self):
        for port in ("0", "65536", "ssh"):
            with self.subTest(port=port):
                self.lab["all"]["vars"]["pve_url"] = f"https://pve.example.invalid:{port}"
                self.assertIn("pve_url", self.execute(ok=False))

    def test_campos_ausentes_mostram_a_vm_e_o_campo(self):
        for field, message in (
            ("ansible_host", "Corrija o campo indicado"),
            ("vm_id", "Corrija o campo indicado"),
            ("vm_ipconfig", "use vm_ipconfig no formato"),
        ):
            with self.subTest(field=field):
                value = self.other.pop(field)
                output = self.execute(ok=False)
                self.other[field] = value
                self.assertIn("lab-services", output)
                self.assertIn(field, output)
                self.assertIn(message, output)

    def test_recusa_campos_fora_dos_formatos_aceitos(self):
        for field, value in (
            ("pve_ca_path", "ca.crt"),
            ("agent_tools_cache_dir", "cache"),
            ("vm_cpu", "host,flags=+aes"),
            ("vm_bridge", "rede com espacos"),
            ("pve_node", "no.invalido"),
            ("pve_storage", "storage/invalido"),
            ("vm_memory_mib", 15),
            ("vm_ipconfig", "ip=192.0.2.5/33,gw=192.0.2.1"),
            ("vm_ipconfig", "ip=192.0.2.5/24,gw=192.0.2.256"),
        ):
            with self.subTest(field=field, value=value), patch.dict(self.other, {field: value}):
                output = self.execute(ok=False)
                self.assertIn("lab-services", output)
                self.assertIn(field, output)

    def test_aceita_ipv4_estatico_e_caminhos_absolutos_no_exemplo_offline(self):
        self.target.update(
            vm_ipconfig="ip=192.0.2.5/24,gw=192.0.2.1",
            agent_tools_cache_dir="",
            pve_ca_path="/exemplo/ca.crt",
        )
        self.other["agent_tools_cache_dir"] = "/exemplo/cache"
        self.assertIn("saldo 1024", self.execute())

    def test_recusa_orcamento_insuficiente(self):
        self.lab["all"]["vars"]["capacity_other_mib"] = 1025
        self.assertIn("orçamento declarado", self.execute(ok=False))

    def test_recusa_booleana_como_string(self):
        self.target["pve_isolation_confirmed"] = "false"
        self.assertIn("identidade e os recursos", self.execute(ok=False))

    def test_github_cli_is_a_per_agent_boolean_not_a_provider(self):
        self.assertIs(self.target["agent_tools_github_cli"], True)
        self.assertNotIn("agent_tools_github_cli", self.other)
        self.target["agent_tools_providers"] = []
        self.execute()
        self.target.pop("agent_tools_github_cli")
        self.execute()
        with patch.dict(self.target, agent_tools_github_cli="false"):
            self.assertIn("agent_tools_github_cli", self.execute(ok=False))
        with patch.dict(self.other, agent_tools_github_cli=True):
            self.assertIn("lab-services", self.execute(ok=False))
        with patch.dict(self.target, agent_tools_providers=["gh"]):
            self.assertIn("agent_tools_providers", self.execute(ok=False))

    def test_t3_connect_opt_out_accepts_booleans_and_rejects_other_types(self):
        for value in (True, False):
            with self.subTest(value=value):
                self.target["agent_tools_t3_connect"] = value
                self.execute()
        self.target.pop("agent_tools_t3_connect", None)
        self.execute()
        for value in ("true", "false", 1):
            with self.subTest(value=value):
                self.target["agent_tools_t3_connect"] = value
                self.assertIn("agent_tools_t3_connect", self.execute(ok=False))

    def test_webapp_accepts_private_https_origin_and_pinned_controller_archive(self):
        self.target.update(
            hermes_enabled=True, hermes_webapp=True,
            hermes_mobile_connector=True,
            hermes_webapp_public_url="https://agent.example.invalid:8443",
            hermes_webapp_bundle_file="/tmp/fixture webapp.tar.gz",
            hermes_webapp_bundle_sha256="a" * 64,
        )
        self.execute()

    def test_webapp_rejects_unsafe_configuration(self):
        self.target.update(hermes_enabled=True, hermes_webapp=True)
        invalid_options = (
            {"hermes_enabled": False},
            {"hermes_webapp": "true"},
            {"hermes_mobile_connector": "true"},
            {"hermes_mobile_connector": True},
            {"hermes_webapp_public_url": "http://agent.example.invalid"},
            {"hermes_webapp_public_url": "HTTPS://Agent.example.invalid"},
            {"hermes_webapp_public_url": "https://192.0.2.1"},
            {"hermes_webapp_public_url": "https://[::1]"},
            {"hermes_webapp": False, "hermes_webapp_public_url": "https://agent.example.invalid"},
            {"hermes_webapp": False, "hermes_webapp_bundle_file": "/tmp/cache", "hermes_webapp_bundle_sha256": "f" * 64},
            {"hermes_webapp_bundle_sha256": "a" * 64},
            {"hermes_webapp_public_url": "https://test-secret@agent.example.invalid"},
            {"hermes_webapp_public_url": "https://agent.example.invalid/path"},
            {"hermes_webapp_public_url": "https://agent.example.invalid?secret=test-secret"},
            {"hermes_webapp_public_url": "https://agent.example.invalid#test-secret"},
            {"hermes_webapp_public_url": "https://agent.example.invalid:65536"},
            {"hermes_webapp_public_url": "https://agent.localhost"},
            {"hermes_webapp_bundle_file": "/tmp/without-digest.tar.gz"},
        )
        for options in invalid_options:
            with self.subTest(options=options), patch.dict(self.target, options):
                output = self.execute(ok=False)
                self.assertIn("Hermes Webapp settings", output)
                self.assertNotIn("test-secret", output)
        self.other.update(hermes_enabled=True, hermes_webapp=True)
        self.assertIn("Hermes Webapp settings", self.execute(ok=False))

    def test_exemplo_nunca_contata_api(self):
        result = self.execute("--check", play="provision", ok=False)
        self.assertIn("Exigir um destino explícito", result)
        self.assertNotIn("Provisionar a VM pelo Proxmox", result)

    def test_recusa_url_de_exemplo_em_maiusculas_mesmo_com_limit(self):
        self.lab["all"]["vars"]["pve_url"] = "https://PVE.EXAMPLE.INVALID.:8006"
        result = self.execute("--limit", "lab-agents", "--check", play="provision", ok=False)
        self.assertIn("Exigir um destino explícito", result)
        self.assertNotIn("Provisionar a VM pelo Proxmox", result)

    def test_inventario_invalido_aborta_antes_da_api(self):
        self.target["vm_id"] = self.other["vm_id"]
        self.assertNotIn("Exigir um destino explícito", self.execute("--check", play="provision", ok=False))

    def test_limit_preserva_a_validacao_antes_do_ssh(self):
        self.target["vm_id"] = self.other["vm_id"]
        for play in ("agents", "verify"):
            with self.subTest(play=play):
                result = self.execute("--check", "--limit", "lab-agents", play=play, ok=False)
                self.assertIn("Impedir colisões", result)
                self.assertNotIn("Confirmar o alvo", result)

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
        self.target.update(ansible_host="AGENTS.EXAMPLE.INVALID.", pve_isolation_confirmed=True)
        result = self.execute("--check", play="agents", ok=False)
        self.assertIn("Confirmar o alvo", result)
        self.assertNotIn("Obter os fatos", result)

    def test_webapp_example_origin_is_not_a_deployment_target(self):
        self.target.update(
            ansible_host="192.0.2.12", pve_isolation_confirmed=True,
            hermes_enabled=True, hermes_webapp=True,
            hermes_webapp_public_url="https://agent.example.invalid:8443",
        )
        for play in ("agents", "verify"):
            with self.subTest(play=play):
                result = self.execute("--check", play=play, ok=False)
                self.assertIn("Confirmar o alvo", result)
                self.assertNotIn("Obter os fatos", result)


if __name__ == "__main__":
    unittest.main()
