"""Run the playbook against a temporary HTTPS API bound to loopback."""

import http.server
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from urllib.parse import parse_qsl, urlsplit
import unittest

import yaml
from test_proxmox_vm import APIEmMemoria, CHAVE, VM

ROOT = Path(__file__).resolve().parents[1]


class Endpoint(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def request_api(self):
        if self.headers.get("Authorization") != "PVEAPIToken=" + self.server.token:
            self.send_error(403)
            return
        request = urlsplit(self.path)
        route = request.path.removeprefix("/api2/json/")
        query = dict(parse_qsl(request.query))
        data = dict(parse_qsl(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()))
        for values in (query, data):
            for key in ("vmid", "current", "full", "newid", "cores", "ciupgrade", "onboot"):
                if key in values:
                    values[key] = int(values[key])
        # The API simulates completed tasks. Unit tests cover polling while tasks are still running.
        api = self.server.api
        if route in api.tarefas:
            api.tarefas[route] = api.tarefas[route][-1:]
        try:
            result = api.chamar(self.command, route, "teste", dados=data, consulta=query)
        except Exception as error:
            self.server.errors.append(str(error))
            self.send_error(500)
            return
        response = json.dumps({"data": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    do_GET = do_PUT = do_POST = request_api


@unittest.skipUnless(shutil.which("openssl"), "Teste HTTPS requer o comando openssl")
class IntegracaoAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        cert = self.path / "ca.crt"
        key = self.path / "server.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-keyout", key, "-out", cert, "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"],
            capture_output=True, check=True,
        )
        server = http.server.HTTPServer(("127.0.0.1", 0), Endpoint)
        self.addCleanup(server.server_close)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        server.token = "demo@pve!test=" + secrets.token_hex()
        server.errors = []
        server.api = APIEmMemoria()
        self.server = server
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        (self.path / "id_ed25519.pub").write_text(CHAVE + " comentario-descartavel\n")
        self.inventory = yaml.safe_load((ROOT / "inventory/example.yml").read_text())
        self.settings = self.inventory["all"]["vars"]
        self.settings.update(
            pve_url=f"https://127.0.0.1:{server.server_port}", pve_ca_path=str(cert),
            pve_storage="destino",
        )

        self.agents = self.inventory["all"]["children"]["agents"]["hosts"]["lab-agents"]
        self.services = self.inventory["all"]["children"]["services"]["hosts"]["lab-services"]

    def move_services_to_agents(self):
        groups = self.inventory["all"]["children"]
        groups["agents"]["hosts"]["lab-z-agents"] = self.services
        del groups["services"]

    def run_make(self, target, ok=True):
        inv = self.path / "hosts.yml"
        inv.write_text(yaml.safe_dump(self.inventory))
        venv = Path(sys.executable).parent.parent
        run = subprocess.run(
            ["make", "--no-print-directory", f"VENV={venv}", f"INVENTORY={inv}", target],
            cwd=ROOT, env=dict(os.environ, PVE_API_TOKEN=self.server.token, ANSIBLE_NOCOLOR="1"),
            capture_output=True, text=True, timeout=45,
        )
        output = run.stdout + run.stderr
        self.assertNotIn(self.server.token, output)
        self.assertNotIn(CHAVE, output)
        self.assertFalse(self.server.errors, self.server.errors)
        self.assertEqual(run.returncode == 0, ok, output)
        return output

    def test_plan_clone_reaplicacao_e_start_com_tls(self):
        api = self.server.api
        self.assertIn("clonar template", self.run_make("plan"))
        self.assertFalse(api.escritas)
        self.run_make("provision")
        self.assertEqual(api.status[VM], "stopped")
        self.assertEqual(api.configs[VM]["name"], "lab-agents")
        api.escritas.clear()
        self.assertIn("sem mudanças", self.run_make("provision"))
        self.assertFalse(api.escritas)
        self.agents["pve_isolation_confirmed"] = False
        self.run_make("start", ok=False)
        self.assertFalse(api.escritas)
        self.agents["pve_isolation_confirmed"] = True
        self.run_make("start")
        self.assertEqual(api.status[VM], "running")
        self.assertEqual([row[1] for row in api.escritas], [f"{VM}/status/start"])

    def test_servicos_sem_ssh_na_vm_ou_acesso_aos_agentes(self):
        # Debian ships an operator group. Cloud-Init cannot create that user's private group.
        self.assertNotEqual(self.services["ansible_user"], "operator")
        self.agents["vm_id"] = 211
        self.services["vm_id"] = 210
        self.services["pve_isolation_confirmed"] = True
        self.run_make("plan-services")
        self.assertFalse(self.server.api.escritas)
        self.run_make("provision-services")
        vm = self.server.api.configs[VM]
        self.assertEqual((vm["name"], vm["ciuser"]), ("lab-services", self.services["ansible_user"]))
        self.assertEqual(self.server.api.status[VM], "stopped")
        self.run_make("start-services")
        self.assertEqual(self.server.api.status[VM], "running")

    def test_segunda_vm_sem_isolamento_impede_todas_as_escritas(self):
        self.move_services_to_agents()
        self.agents["pve_isolation_confirmed"] = True

        result = self.run_make("start", ok=False)
        self.assertIn("Em 'lab-z-agents'", result)
        self.assertIn("vm.pve_isolation_confirmed", result)
        self.assertNotIn("Provisionar a VM pelo Proxmox", result)
        self.assertFalse(self.server.api.escritas)

    def test_ca_ausente_na_segunda_vm_impede_todas_as_escritas(self):
        self.move_services_to_agents()
        self.services["pve_ca_path"] = str(self.path / "ausente.crt")

        result = self.run_make("provision", ok=False)
        self.assertIn("Em 'lab-z-agents'", result)
        self.assertIn("vm.pve_ca_path", result)
        self.assertNotIn("Provisionar a VM pelo Proxmox", result)
        self.assertFalse(self.server.api.escritas)

    def test_certificado_desconhecido_interrompe_antes_da_escrita(self):
        del self.settings["pve_ca_path"]
        self.assertIn("TLS", self.run_make("provision", ok=False))
        self.assertFalse(self.server.api.escritas)


if __name__ == "__main__":
    unittest.main()
