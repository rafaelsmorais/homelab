import base64
import json
import ssl
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, quote

from roles.proxmox_vm.library import homelab_proxmox_vm as pve


NODE = "labnode"
NO = f"nodes/{NODE}"
MODELO = f"{NO}/qemu/9000"
VM = f"{NO}/qemu/210"
TOKEN_FICTICIO = "ansible@pve!teste=valor-ficticio"
CHAVE = "ssh-ed25519 " + base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32)).decode()


class APIEmMemoria:
    def __init__(self):
        self.configs = {MODELO: {
            "name": "debian-template", "template": 1, "digest": "a" * 40,
            "ostype": "l26", "scsi0": "origem:base-9000-disk-0,size=4G",
            "ide2": "origem:vm-9000-cloudinit,media=cdrom", "net0": "virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr0",
        }}
        self.status = {MODELO: "stopped"}
        self.ha = False
        self.pendencias = {}
        self.recursos_extras = []
        self.acl = 1
        self.id_livre = 210
        self.tamanho = 4 * pve.GIB
        self.dono = 210
        self.escritas = []
        self.tarefas = {}
        self.falha = None
        self.enquetes = 0
        self.digests = 0

    def chamar(self, metodo, rota, operacao, *, dados=None, consulta=None):
        if metodo == "GET":
            if rota == "access/permissions" and consulta == {"path": "/vms"}:
                return {"/vms": {"VM.Audit": self.acl}}
            if rota == "cluster/resources" and consulta == {"type": "vm"}:
                return [{"vmid": int(vm.split("/")[-1]), "type": "qemu", "node": NODE}
                        for vm in self.configs] + self.recursos_extras
            if rota == "cluster/nextid" and consulta == {"vmid": 210}:
                return self.id_livre
            if rota == f"{NO}/storage/origem/content" and consulta == {"content": "images", "vmid": 9000}:
                return [{"vmid": 9000, "volid": "origem:base-9000-disk-0", "size": 4 * pve.GIB}]
            if rota == f"{NO}/storage/destino/content" and consulta == {"content": "images", "vmid": 210}:
                return [{"vmid": self.dono, "volid": "destino:vm-210-disk-0", "size": self.tamanho},
                        {"vmid": 210, "volid": "destino:vm-210-cloudinit", "size": 4 * 1024**2}]
            if rota in self.tarefas:
                self.enquetes += 1
                return self.tarefas[rota].pop(0)
            if rota.endswith("/pending"):
                vm = rota.removesuffix("/pending")
                return [{"key": campo, "value": valor} for campo, valor in self.configs.get(vm, {}).items()] + self.pendencias.get(vm, [])
            if rota.endswith("/config") and consulta == {"current": 1}:
                return self.configs[rota.removesuffix("/config")].copy()
            if rota.endswith("/status/current"):
                vm = rota.removesuffix("/status/current")
                return {"status": self.status[vm], "qmpstatus": self.status[vm], "ha": {"managed": int(self.ha)}}
        else:
            self.escritas.append((metodo, rota, deepcopy(dados)))
            if rota == f"{MODELO}/clone" and metodo == "POST":
                if self.falha != "clonar template":
                    assert dados["full"] == 1 and dados["storage"] == "destino"
                    config = self.configs[MODELO].copy()
                    del config["template"]
                    nic = config["net0"].replace("AA:BB:CC:DD:EE:FF", "12:34:56:78:90:AB")
                    config.update(name=dados["name"], description=dados["description"],
                                  scsi0="destino:vm-210-disk-0,size=4G", ide2="destino:vm-210-cloudinit,media=cdrom",
                                  net0=nic)
                    self.configs[VM] = config
                    self.status[VM] = "stopped"
                return self.criar_tarefa(operacao)
            if rota == f"{VM}/config" and metodo == "PUT":
                config = self.configs[VM]
                assert self.status[VM] == "stopped" and config["digest"] == dados["digest"]
                config.update({chave: valor for chave, valor in dados.items() if chave not in ("digest", "delete")})
                if "delete" in dados:
                    del config[dados["delete"]]
                self.mudar_digest()
                return None
            if rota == f"{VM}/resize" and metodo == "PUT":
                assert self.status[VM] == "stopped" and dados["digest"] == self.configs[VM]["digest"]
                assert dados["disk"] == "scsi0" and dados["size"].endswith("G") and not dados["size"].startswith("+")
                if self.falha != operacao:
                    self.tamanho = int(dados["size"][:-1]) * pve.GIB
                    self.mudar_digest()
                return self.criar_tarefa(operacao)
            if rota == f"{VM}/cloudinit" and metodo == "PUT":
                assert self.status[VM] == "stopped"
                if self.falha == operacao:
                    raise pve.ErroProvisionamento("Falha de Cloud-Init simulada")
                self.mudar_digest()
                return None
            if rota == f"{VM}/status/start" and metodo == "POST":
                assert self.configs[VM]["description"].endswith("state=ready")
                self.status[VM] = "running"
                return self.criar_tarefa(operacao)
        raise AssertionError(f"Chamada inesperada no simulador: {metodo} {rota}")

    def mudar_digest(self):
        self.digests += 1
        self.configs[VM]["digest"] = f"{self.digests:040x}"

    def criar_tarefa(self, operacao):
        upid = f"UPID:{NODE}:0000050A:00000005:500FF100:fake:210:ansible@pve!teste:"
        rota = f"{NO}/tasks/{quote(upid, safe='')}/status"
        self.tarefas[rota] = [
            {"status": "running"},
            {"status": "stopped", "exitstatus": TOKEN_FICTICIO if self.falha == operacao else "OK"},
        ]
        return upid


class Provisionamento(unittest.TestCase):
    def setUp(self):
        self.params = {
            "pve_node": NODE, "pve_template_id": 9000, "pve_storage": "destino",
            "pve_start": False, "pve_isolation_confirmed": False,
            "vm_name": "lab-agents", "vm_user": "agent", "vm_id": 210, "vm_cores": 2,
            "vm_memory_mib": 2560, "vm_disk_gib": 8, "vm_ipconfig": "ip=dhcp", "vm_bridge": "vmbr10",
            "vm_vlan": 110, "vm_cpu": "host",
        }
        self.api = APIEmMemoria()
        pausa = patch.object(pve.time, "sleep")
        pausa.start()
        self.addCleanup(pausa.stop)

    def executar(self, check=False, **params):
        params = self.params | params
        pve.validar_entrada(params)
        provisionador = pve.Provisionador(self.api, params, CHAVE, check_mode=check)
        provisionador.executar()
        return provisionador.acoes

    def test_cria_desligada_e_reaplica_sem_escritas(self):
        self.assertEqual(self.executar(), ["clonar template", "configurar VM", "expandir scsi0", "preparar Cloud-Init",
                                           "registrar VM preparada"])
        config = self.api.configs[VM]
        self.assertEqual(self.api.enquetes, 4)
        self.assertEqual(config["net0"], "virtio=12:34:56:78:90:AB,bridge=vmbr10,firewall=1,tag=110")
        self.assertEqual(config["sshkeys"], quote(CHAVE, safe=""))
        self.assertEqual(config["ipconfig0"], "ip=dhcp")
        self.assertEqual((config["ciuser"], config["ciupgrade"]), ("agent", 0))
        self.assertFalse(config.get("onboot"))
        self.assertEqual(self.api.status[VM], "stopped")
        self.api.escritas.clear()
        self.assertEqual(self.executar(), [])
        self.assertEqual(self.api.escritas, [])

    def test_check_mode_prevê_criação_e_reaplicação(self):
        self.assertEqual(self.executar(check=True, pve_start=True, pve_isolation_confirmed=True),
                         ["clonar template", "configurar VM", "expandir scsi0", "preparar Cloud-Init",
                          "registrar VM preparada", "ligar VM"])
        self.assertEqual(self.api.escritas, [])
        self.executar()
        self.api.escritas.clear()
        self.assertEqual(self.executar(check=True, vm_disk_gib=9), ["expandir scsi0"])
        self.assertEqual(self.api.escritas, [])

    def test_normaliza_apenas_uma_quebra_final_na_marca(self):
        self.executar()
        self.api.escritas.clear()
        marca = self.api.configs[VM]["description"]
        self.api.configs[VM]["description"] = marca + "\n"
        self.assertEqual(self.executar(), [])
        for sufixo in ("\n\n", "\ntexto", " ", "-outra"):
            self.api.configs[VM]["description"] = marca + sufixo
            with self.subTest(sufixo=sufixo), self.assertRaisesRegex(pve.ErroProvisionamento, "sem a marca"):
                self.executar()
        self.assertEqual(self.api.escritas, [])

    def test_storage_com_numeros_decimais_em_texto(self):
        chamar = self.api.chamar

        def como_texto(metodo, rota, *args, **kwargs):
            dados = chamar(metodo, rota, *args, **kwargs)
            if rota.endswith("/content"):
                for volume in dados:
                    volume.update(vmid=str(volume["vmid"]), size=str(volume["size"]))
            return dados

        with patch.object(self.api, "chamar", side_effect=como_texto):
            self.executar()
            self.assertEqual(self.executar(), [])
            for invalido in (True, 1.5, " +1", "2e10", "1.25", "4G", "٣", None):
                with self.subTest(tamanho=invalido), self.assertRaisesRegex(pve.ErroProvisionamento, "tamanho exato"):
                    self.api.tamanho = invalido
                    self.executar()

    def test_escrita_recusada_nao_e_contada_como_mudanca(self):
        vm = pve.Provisionador(self.api, self.params, CHAVE)
        with patch.object(self.api, "chamar", side_effect=pve.ErroProvisionamento("HTTP 403")):
            with self.assertRaisesRegex(pve.ErroProvisionamento, "403"):
                vm.escrever("POST", f"{MODELO}/clone", "clonar template", tarefa=True)
        self.assertEqual(vm.acoes, [])

    def test_start_requer_dois_booleanos_e_preserva_vm_ligada(self):
        for params in ({"pve_start": True}, {"pve_start": "true", "pve_isolation_confirmed": True}):
            with self.subTest(params=params), self.assertRaises(pve.ErroProvisionamento):
                self.executar(**params)
        self.assertEqual(self.api.escritas, [])
        self.executar()
        self.assertEqual(self.executar(pve_start=True, pve_isolation_confirmed=True), ["ligar VM"])
        self.assertEqual(self.executar(), [])
        self.assertEqual(self.executar(pve_start=True, pve_isolation_confirmed=True), [])
        self.assertEqual(self.api.status[VM], "running")

    def test_falha_assincrona_do_clone_impede_demais_etapas(self):
        self.api.falha = "clonar template"
        with self.assertRaisesRegex(pve.ErroProvisionamento, "clonar template falhou") as erro:
            self.executar(pve_start=True, pve_isolation_confirmed=True)
        self.assertNotIn(TOKEN_FICTICIO, str(erro.exception))
        self.assertEqual([(metodo, rota) for metodo, rota, _ in self.api.escritas], [("POST", f"{MODELO}/clone")])

    def test_redimensionamento_pode_ser_retentado_apos_falha_parcial(self):
        self.api.falha = "expandir scsi0"
        with self.assertRaisesRegex(pve.ErroProvisionamento, "expandir scsi0 falhou"):
            self.executar(pve_start=True, pve_isolation_confirmed=True)
        self.assertEqual(self.api.status[VM], "stopped")
        self.assertTrue(self.api.configs[VM]["description"].endswith("state=preparing"))
        self.api.falha = None
        self.assertEqual(self.executar(pve_start=True, pve_isolation_confirmed=True),
                         ["expandir scsi0", "preparar Cloud-Init", "registrar VM preparada", "ligar VM"])

    def test_falha_ao_gerar_cloud_init_mantem_marca_inicial(self):
        self.api.falha = "preparar Cloud-Init"
        with self.assertRaisesRegex(pve.ErroProvisionamento, "Falha de Cloud-Init"):
            self.executar()
        self.assertTrue(self.api.configs[VM]["description"].endswith("state=preparing"))
        self.api.falha = None
        self.assertEqual(self.executar(), ["preparar Cloud-Init", "registrar VM preparada"])

    def test_colisao_de_id_recusa_vm_alheia_e_id_inicialmente_invisivel(self):
        self.api.id_livre = 500
        with self.assertRaisesRegex(pve.ErroProvisionamento, "VMID está livre"):
            self.executar()
        self.api.configs[VM] = {"name": "lab-agents", "digest": "a" * 40, "description": pve.MARCA}
        with self.assertRaisesRegex(pve.ErroProvisionamento, "sem a marca de gestão"):
            self.executar()
        with self.assertRaisesRegex(pve.ErroProvisionamento, "colide com pve_template_id"):
            self.executar(pve_template_id=210)
        self.assertEqual(self.api.escritas, [])

    def test_colisao_de_nome_consulta_hostname_pendente_em_outro_no(self):
        self.api.recursos_extras = [{"vmid": 702, "type": "lxc", "node": "outro", "name": "nome-antigo"}]
        self.api.pendencias["nodes/outro/lxc/702"] = [{"key": "hostname", "value": "nome-antigo", "pending": "LAB-AGENTS"}]
        with self.assertRaisesRegex(pve.ErroProvisionamento, "nome desejado já pertence"):
            self.executar()
        self.assertEqual(self.api.escritas, [])

    def test_recusa_sem_auditoria_propagada(self):
        self.api.acl = 0
        with self.assertRaisesRegex(pve.ErroProvisionamento, "VM.Audit propagado"):
            self.executar()
        self.assertEqual(self.api.escritas, [])

    def test_template_inadequado_falha_antes_do_clone(self):
        original = self.api.configs[MODELO].copy()
        for campo, valor in (("template", 0), ("ide2", "none,media=cdrom"), ("net1", "virtio"),
                             ("onboot", 1), ("cipassword", "**********"), ("cicustom", "local:snippets/a.yml")):
            with self.subTest(campo=campo), self.assertRaises(pve.ErroProvisionamento):
                self.api.configs[MODELO] = original | {campo: valor}
                self.executar()
        self.assertEqual(self.api.escritas, [])

    def test_tamanho_menor_que_o_template_falha_antes_do_clone(self):
        with self.assertRaisesRegex(pve.ErroProvisionamento, "scsi0 é maior"):
            self.executar(vm_disk_gib=3)
        self.assertEqual(self.api.escritas, [])

    def test_impede_compartilhamentos_e_discos_adicionais_antes_do_clone_e_do_start(self):
        self.api.configs[MODELO].update(serial0="socket", ide3="none,media=cdrom")
        for vm in (MODELO, VM):
            if vm == VM:
                self.executar()
                self.api.escritas.clear()
            original = self.api.configs[vm].copy()
            for campo, valor in (("virtiofs0", "dirid=projetos"), ("parallel0", "/dev/parport0"),
                                 ("serial0", "/dev/ttyS0"), ("hostpci0", "mapping=gpu"), ("usb1", "host=1-1"),
                                 ("scsi1", "origem:vm-300-disk-1"), ("ide3", "local:iso/data.iso,media=cdrom")):
                with self.subTest(vm=vm, campo=campo), self.assertRaises(pve.ErroProvisionamento):
                    self.api.configs[vm] = original | {campo: valor}
                    self.executar(pve_start=True, pve_isolation_confirmed=True)
            self.api.configs[vm] = original
            self.assertEqual(self.api.escritas, [])

    def test_timeout_aguarda_recuperação_sem_escrever_novamente(self):
        with patch.object(pve.time, "monotonic", side_effect=[0, 1, pve.TEMPO_TAREFA + 1]):
            with self.assertRaisesRegex(pve.ErroProvisionamento, "Tempo limite ao clonar template"):
                self.executar(pve_start=True, pve_isolation_confirmed=True)
        self.assertEqual(len(self.api.escritas), 1)
        self.assertEqual(self.api.status[VM], "stopped")
        self.assertEqual(self.executar(), ["configurar VM", "expandir scsi0", "preparar Cloud-Init", "registrar VM preparada"])

    def test_recusa_reduzir_disco_alterar_rede_pronta_ou_usar_volume_alheio(self):
        self.executar()
        self.api.escritas.clear()
        with self.assertRaisesRegex(pve.ErroProvisionamento, "scsi0 é maior"):
            self.executar(vm_disk_gib=7)
        with self.assertRaisesRegex(pve.ErroProvisionamento, "Rede ou Cloud-Init divergiram"):
            self.executar(vm_bridge="vmbr20", vm_disk_gib=9)
        self.api.dono = 211
        with self.assertRaisesRegex(pve.ErroProvisionamento, "não confirmou a propriedade"):
            self.executar(vm_disk_gib=9)
        self.assertEqual(self.api.escritas, [])

    def test_configuração_parada_pode_expandir_e_vm_ligada_recusa_drift(self):
        self.executar()
        self.api.configs[VM].update(onboot=1, memory="current=2560", cpu="cputype=host", sockets=1)
        self.assertEqual(self.executar(vm_disk_gib=10), ["configurar VM", "expandir scsi0"])
        self.assertEqual(self.api.configs[VM]["onboot"], 0)
        self.api.status[VM] = "running"
        with self.assertRaisesRegex(pve.ErroProvisionamento, "VM ligada tem divergências"):
            self.executar(vm_disk_gib=10, vm_cores=3)

    def test_recusa_vm_bloqueada_com_pendencias_ou_ha(self):
        self.executar()
        self.api.escritas.clear()
        self.api.configs[VM]["lock"] = "clone"
        with self.assertRaisesRegex(pve.ErroProvisionamento, "bloqueada"):
            self.executar()
        del self.api.configs[VM]["lock"]
        self.api.pendencias[VM] = [{"key": "net0", "pending": "virtio=12:34:56:78:90:AB,bridge=vmbr1"}]
        with self.assertRaisesRegex(pve.ErroProvisionamento, "alterações pendentes"):
            self.executar()
        self.api.pendencias.clear()
        self.api.ha = True
        with self.assertRaisesRegex(pve.ErroProvisionamento, "fora do HA"):
            self.executar()
        self.assertEqual(self.api.escritas, [])

    def test_ip_estatico_sem_vlan_preserva_mac_e_remove_vlan_herdada(self):
        self.api.configs[MODELO]["net0"] += ",tag=200"
        self.executar(vm_vlan=None, vm_ipconfig="ip=192.0.2.5/24,gw=192.0.2.1")
        self.assertEqual(self.api.configs[VM]["ipconfig0"], "ip=192.0.2.5/24,gw=192.0.2.1")
        self.assertNotIn("tag=", self.api.configs[VM]["net0"])


class Transporte(unittest.TestCase):
    def test_chave_publica_sem_comentario_ou_dados_adicionais(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta, "id.pub")
            arquivo.write_text(f"{CHAVE} comentario-local\n", encoding="utf-8")
            self.assertEqual(pve.ler_chave_publica(arquivo), CHAVE)
            arquivo.write_text("arquivo de formato inválido\n", encoding="utf-8")
            with self.assertRaisesRegex(pve.ErroProvisionamento, "chave pública OpenSSH"):
                pve.ler_chave_publica(arquivo)

    def test_tls_validado_e_formulario_codificado(self):
        api = pve.ProxmoxAPI("https://pve.example.invalid:8006", None, TOKEN_FICTICIO)
        self.assertTrue(api.contexto.check_hostname)
        self.assertEqual(api.contexto.verify_mode, ssl.CERT_REQUIRED)
        with patch.object(pve.http.client, "HTTPSConnection") as https:
            conexao = https.return_value
            conexao.getresponse.return_value = Mock(status=200, read=Mock(return_value=json.dumps({"data": None}).encode()))
            api.chamar("PUT", f"{VM}/config", "configurar VM", dados={"sshkeys": quote(CHAVE, safe="")})
            https.assert_called_once_with("pve.example.invalid", 8006, context=api.contexto, timeout=60)
            args, kwargs = conexao.request.call_args
            self.assertEqual(args, ("PUT", f"/api2/json/{VM}/config"))
            self.assertEqual(kwargs["headers"]["Authorization"], f"PVEAPIToken={TOKEN_FICTICIO}")
            self.assertEqual(parse_qs(kwargs["body"]), {"sshkeys": [quote(CHAVE, safe="")]})
            conexao.close.assert_called_once()

    def test_redirecionamento_recusado_sem_vazar_corpo_ou_token(self):
        api = pve.ProxmoxAPI("https://pve.example.invalid:8006", None, TOKEN_FICTICIO)
        with patch.object(pve.http.client, "HTTPSConnection") as https:
            resposta = Mock(status=307, read=Mock(return_value=TOKEN_FICTICIO.encode()))
            https.return_value.getresponse.return_value = resposta
            with self.assertRaisesRegex(pve.ErroProvisionamento, "HTTP 307") as erro:
                api.chamar("GET", "cluster/resources", "listar VMs")
            self.assertNotIn(TOKEN_FICTICIO, str(erro.exception))
            resposta.read.assert_not_called()
            https.return_value.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
