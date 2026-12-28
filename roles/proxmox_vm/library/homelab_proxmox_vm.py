#!/usr/bin/python
"""Provisionamento de uma VM Debian via API HTTPS do Proxmox VE."""

import base64
import http.client
import ipaddress
import json
import os
import re
import ssl
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit


GIB = 1024**3
VMID_MAX = 999_999_999
TEMPO_TAREFA = 1800
MARCA = "homelab/ansible/proxmox_vm:v1"
ROTULO_DNS = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
IDENTIFICADOR = r"[a-zA-Z0-9][a-zA-Z0-9_.-]*"
MAC = r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}"
DISPOSITIVO_DISCO = r"(?:ide|sata|scsi|virtio)\d+"
VOLUME_CLOUD_INIT = r"[:/](?:vm-\d+-)?cloudinit(?:\.[a-z0-9]+)?$"
CHAVE_SSH = r"ssh-(?:ed25519|rsa)|ecdsa-sha2-nistp(?:256|384|521)|sk-(?:ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com"


class ErroProvisionamento(Exception):
    pass


def exigir(condicao, mensagem):
    if not condicao:
        raise ErroProvisionamento(mensagem)


def inteiro_positivo(params, campo, minimo, maximo=None):
    valor = params[campo]
    exigir(type(valor) is int and valor >= minimo and (maximo is None or valor <= maximo),
           f"{campo} deve ser um inteiro no intervalo aceito pelo Proxmox.")


def interpretar_ipconfig(valor):
    if valor == "ip=dhcp":
        return valor
    partes = re.fullmatch(r"ip=([0-9.]+/[0-9]{1,2}),gw=([0-9.]+)", valor)
    exigir(partes is not None, "vm_ipconfig deve ser ip=dhcp ou ip=IPv4/CIDR,gw=IPv4.")
    try:
        ip = ipaddress.IPv4Interface(partes[1])
        gateway = ipaddress.IPv4Address(partes[2])
    except ValueError:
        raise ErroProvisionamento("vm_ipconfig contém endereço, prefixo IPv4 ou gateway inválido.") from None
    return f"ip={ip},gw={gateway}"


def ler_chave_publica(caminho):
    arquivo = Path(caminho)
    exigir(arquivo.is_absolute() and arquivo.is_file(),
           "pve_pubkey_file deve apontar para um arquivo público SSH absoluto no controlador.")
    try:
        with arquivo.open(encoding="utf-8") as entrada:
            linhas = entrada.read(16385).strip().splitlines()
        if len(linhas) == 1 and len(linhas[0]) <= 16384:
            tipo, chave, *_ = linhas[0].split()
            if re.fullmatch(CHAVE_SSH, tipo):
                dados = base64.b64decode(chave, validate=True)
                prefixo = len(tipo).to_bytes(4, "big") + tipo.encode("ascii")
                if dados.startswith(prefixo) and len(dados) > len(prefixo):
                    # O comentário pode conter dados locais e não faz parte da chave.
                    return f"{tipo} {chave}"
    except (OSError, ValueError):
        pass
    raise ErroProvisionamento("pve_pubkey_file deve conter uma única chave pública OpenSSH válida.")


def validar_entrada(params):
    for campo in ("pve_template_id", "vm_id"):
        inteiro_positivo(params, campo, 100, VMID_MAX)
    exigir(params["vm_id"] != params["pve_template_id"], "vm_id colide com pve_template_id.")
    inteiro_positivo(params, "vm_cores", 1)
    inteiro_positivo(params, "vm_memory_mib", 16)
    inteiro_positivo(params, "vm_disk_gib", 1)
    if params["vm_vlan"] is not None:
        inteiro_positivo(params, "vm_vlan", 1, 4094)
    for campo in ("pve_start", "pve_isolation_confirmed"):
        exigir(type(params[campo]) is bool, f"{campo} deve ser um booleano YAML.")
    exigir(not params["pve_start"] or params["pve_isolation_confirmed"],
           "Configure e verifique o isolamento de rede e firewall externo antes de definir "
           "pve_isolation_confirmed: true para ligar a VM.")
    formatos = {
        "vm_name": ROTULO_DNS,
        "vm_user": r"[a-z_][a-z0-9_-]{0,31}",
        "pve_node": ROTULO_DNS,
        "pve_storage": IDENTIFICADOR,
        "vm_bridge": r"[a-zA-Z][a-zA-Z0-9_.-]{0,14}",
        "vm_cpu": IDENTIFICADOR,
    }
    for campo, formato in formatos.items():
        exigir(re.fullmatch(formato, params[campo]) is not None, f"Valor inválido para {campo}.")


class ProxmoxAPI:
    def __init__(self, url, ca_path, token):
        try:
            destino = urlsplit(url)
            porta = destino.port
        except ValueError:
            raise ErroProvisionamento("pve_url inválida.") from None
        exigir(destino.scheme == "https" and destino.hostname and not destino.username
               and "@" not in destino.netloc and destino.path in ("", "/")
               and url.isprintable() and not any(c.isspace() for c in url) and "#" not in url and "?" not in url
               and (porta is None or porta > 0),
               "pve_url deve conter somente a origem HTTPS do Proxmox, sem /api2/json.")
        exigir(re.fullmatch(r"[^@!=\s]+@[^@!=\s]+![^@!=\s]+=[!-~]+", token, flags=re.ASCII)
               and token.isascii() and token.isprintable(),
               "Defina PVE_API_TOKEN no ambiente no formato USER@REALM!ID=SECRET.")
        if ca_path is not None:
            exigir(Path(ca_path).is_absolute() and Path(ca_path).is_file(),
                   "pve_ca_path deve apontar para um arquivo de CA absoluto no controlador.")
        try:
            self.contexto = ssl.create_default_context()
            if ca_path is not None:
                self.contexto.load_verify_locations(cafile=ca_path)
        except (OSError, ValueError):
            raise ErroProvisionamento("Não foi possível carregar a CA do Proxmox.") from None
        self.host = destino.hostname
        self.porta = porta
        self.auth = f"PVEAPIToken={token}"

    def chamar(self, metodo, rota, operacao, *, dados=None, consulta=None):
        caminho = f"/api2/json/{rota}"
        if consulta:
            caminho = f"{caminho}?{urlencode(consulta)}"
        headers = {"Authorization": self.auth, "Accept": "application/json"}
        corpo = None
        if dados is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            corpo = urlencode(dados)
        # HTTPSConnection verifica TLS e não segue redirecionamentos nem usa proxies de ambiente.
        conexao = http.client.HTTPSConnection(self.host, self.porta, context=self.contexto, timeout=60)
        try:
            conexao.request(metodo, caminho, body=corpo, headers=headers)
            resposta = conexao.getresponse()
            exigir(200 <= resposta.status < 300,
                   f"Proxmox retornou HTTP {resposta.status} ao {operacao}. Verifique ACL, estado e tarefas no Proxmox.")
            resultado = json.loads(resposta.read())
        except (OSError, ValueError, http.client.HTTPException):
            raise ErroProvisionamento(
                f"Falha de conexão, TLS ou resposta ao {operacao}. Verifique certificado e tarefas no Proxmox."
            ) from None
        finally:
            conexao.close()
        exigir(isinstance(resultado, dict) and "data" in resultado and not resultado.get("errors"),
               f"Resposta inesperada ao {operacao}. Consulte as tarefas no Proxmox.")
        return resultado["data"]


def mapa_propriedades(valor, padrao=None):
    """Interpreta as opções de VM serializadas como valor,chave=valor."""
    exigir(isinstance(valor, str) and valor, "Propriedades da VM ausentes ou inválidas. Revise a configuração.")
    opcoes = {}
    for indice, item in enumerate(valor.split(",")):
        chave, separador, conteudo = item.partition("=")
        if not separador and indice == 0 and padrao is not None:
            chave, conteudo = padrao, chave
        exigir(chave and conteudo and chave not in opcoes,
               "Propriedades da VM ambíguas. Revise a configuração no Proxmox.")
        opcoes[chave] = conteudo
    return opcoes


def nic_net0(config):
    exigir({chave for chave in config if re.fullmatch(r"net\d+", chave)} == {"net0"},
           "É necessária uma única interface QEMU em net0. Revise a VM ou o template.")
    rede = mapa_propriedades(config["net0"], "model")
    if "model" not in rede:
        # O Proxmox também serializa o par modelo/MAC como virtio=AA:BB:CC:DD:EE:FF.
        pares = [(chave, valor) for chave, valor in rede.items() if re.fullmatch(MAC, valor)]
        if len(pares) == 1:
            modelo, mac = pares[0]
            del rede[modelo]
            rede.update(model=modelo, macaddr=mac)
    exigir(re.fullmatch(IDENTIFICADOR, rede.get("model", "")) and re.fullmatch(MAC, rede.get("macaddr", "")),
           "Não foi possível identificar modelo e MAC de net0. Revise a VM ou o template.")
    exigir("trunks" not in rede, "net0 usa trunks de VLAN. Revise a configuração de rede antes de prosseguir.")
    return rede


def volumes(config):
    exigir("scsi0" in config, "A VM ou o template precisa de um disco de sistema em scsi0.")
    raiz = mapa_propriedades(config["scsi0"], "file")
    exigir(raiz.get("media") != "cdrom" and raiz.get("file") and ":" in raiz["file"],
           "scsi0 precisa apontar para um disco de sistema gerenciado por um storage do Proxmox.")
    cloud_init = []
    for chave, valor in config.items():
        if chave == "scsi0" or not re.fullmatch(DISPOSITIVO_DISCO, chave):
            continue
        disco = mapa_propriedades(valor, "file")
        arquivo = disco.get("file", "")
        if disco.get("media") == "cdrom" and arquivo == "none":
            continue
        exigir(disco.get("media") == "cdrom" and re.search(VOLUME_CLOUD_INIT, arquivo),
               "Há um disco ou mídia adicional. Deixe apenas scsi0 e a unidade Cloud-Init.")
        cloud_init.append(arquivo)
    exigir(len(cloud_init) == 1, "A VM ou o template precisa de uma única unidade Cloud-Init.")
    return raiz["file"], cloud_init[0]


def checar_config(config):
    exigir(not config.get("lock"),
           "Configuração bloqueada no Proxmox. Aguarde a tarefa e verifique o resultado antes de reaplicar.")
    perigosas = {"cipassword", "cicustom", "args", "hookscript"}
    mapeamentos = any(re.fullmatch(r"(?:hostpci|usb|virtiofs|parallel)\d+", chave)
                       or (re.fullmatch(r"serial\d+", chave) and valor != "socket")
                       for chave, valor in config.items())
    exigir(not (perigosas & config.keys()) and not mapeamentos,
           "A configuração tem senha, Cloud-Init customizado, opções QEMU avançadas, script ou acesso ao host. "
           "Revise a VM ou use um template Debian padrão.")
    exigir(config.get("citype", "nocloud") == "nocloud" and not config.get("ostype", "").startswith("win"),
           "Use um template Debian compatível com Cloud-Init NoCloud.")


def habilitado(valor):
    return valor not in (None, False, 0, "0")


def numero_api(valor):
    """Aceita inteiros JSON ou dígitos decimais de um plugin de armazenamento."""
    if type(valor) is int:
        return valor
    if isinstance(valor, str) and re.fullmatch(r"[0-9]{1,20}", valor):
        return int(valor)
    return None


class Provisionador:
    def __init__(self, api, params, chave, check_mode=False):
        self.api = api
        self.params = params
        self.chave = chave
        self.check_mode = check_mode
        self.id = params["vm_id"]
        self.modelo_id = params["pve_template_id"]
        self.nome = params["vm_name"]
        self.node = params["pve_node"]
        self.storage = params["pve_storage"]
        self.tamanho = params["vm_disk_gib"] * GIB
        self.ipconfig = interpretar_ipconfig(params["vm_ipconfig"])
        self.no = f"nodes/{self.node}"
        self.vm = f"{self.no}/qemu/{self.id}"
        marca = f"{MARCA} node={self.node} template={self.modelo_id} vmid={self.id} name={self.nome}"
        self.preparando = f"{marca} state=preparing"
        self.pronta = f"{marca} state=ready"
        self.acoes = []

    def recursos(self):
        lista = self.api.chamar("GET", "cluster/resources", "listar VMs e contêineres", consulta={"type": "vm"})
        exigir(isinstance(lista, list), "Resposta inesperada ao listar os IDs do cluster.")
        recursos = {}
        for item in lista:
            exigir(isinstance(item, dict) and type(item.get("vmid")) is int and item["vmid"] not in recursos
                   and item.get("type") in ("qemu", "lxc") and re.fullmatch(ROTULO_DNS, str(item.get("node", ""))),
                   "Recurso de VM inesperado ao conferir colisões no cluster.")
            vmid = item["vmid"]
            recursos[vmid] = item
            if vmid == self.id:
                continue
            # O nome em /cluster/resources pode vir de estatísticas com atraso.
            rota = f"nodes/{item['node']}/{item['type']}/{vmid}/pending"
            chave = "name" if item["type"] == "qemu" else "hostname"
            padrao = f"vm{vmid}" if item["type"] == "qemu" else f"CT{vmid}"
            nomes = [padrao]
            for opcao in self.pendentes(rota):
                if opcao.get("key") == chave:
                    nomes = [opcao.get("value") or padrao, opcao.get("pending")]
                    if habilitado(opcao.get("delete")):
                        nomes.append(padrao)
                    break
            exigir(not any(isinstance(nome, str) and nome.rstrip(".").casefold() == self.nome.casefold()
                           for nome in nomes),
                   "O nome desejado já pertence a outro guest no cluster. Corrija o inventário.")
        return recursos

    def pendentes(self, rota):
        valores = self.api.chamar("GET", rota, "verificar configurações atuais e pendentes")
        exigir(isinstance(valores, list) and all(isinstance(item, dict) for item in valores),
               "Resposta inesperada ao verificar configurações atuais e pendentes.")
        return valores

    def configuracao_atual(self, vm):
        config = self.api.chamar("GET", f"{vm}/config", "ler a configuração", consulta={"current": 1})
        exigir(isinstance(config, dict) and re.fullmatch(r"[0-9a-f]{40}", str(config.get("digest"))),
               "Configuração do Proxmox sem digest válido.")
        if isinstance(config.get("description"), str):
            config["description"] = config["description"].removesuffix("\n")
        checar_config(config)
        pendentes = self.pendentes(f"{vm}/pending")
        exigir(not any("pending" in item or habilitado(item.get("delete")) for item in pendentes),
               "Há alterações pendentes no Proxmox. Revise e resolva as alterações antes de reaplicar.")
        return config

    def estado(self, vm):
        atual = self.api.chamar("GET", f"{vm}/status/current", "consultar o estado da VM")
        exigir(isinstance(atual, dict) and atual.get("status") in ("stopped", "running"),
               "Estado da VM inconclusivo. Revise o estado no Proxmox.")
        ha = atual.get("ha")
        exigir(isinstance(ha, dict) and "managed" in ha and not habilitado(ha["managed"]),
               "A VM precisa estar fora do HA do Proxmox. Revise os recursos de HA antes de prosseguir.")
        exigir(atual.get("qmpstatus", atual["status"]) == atual["status"],
               "A VM está em um estado especial do QEMU. Revise o estado no Proxmox.")
        return atual["status"]

    def discos_verificados(self, config, vmid):
        raiz, cloud_init = volumes(config)
        storage_raiz = raiz.split(":", 1)[0]
        exigir(re.fullmatch(IDENTIFICADOR, storage_raiz), "Storage de scsi0 inválido.")
        if vmid == self.id:
            exigir(storage_raiz == self.storage and cloud_init.startswith(f"{self.storage}:"),
                   "scsi0 ou Cloud-Init estão fora de pve_storage. Revise a localização dos volumes no Proxmox.")
        lista = self.api.chamar("GET", f"{self.no}/storage/{storage_raiz}/content", "conferir volumes e tamanho de scsi0",
                                consulta={"content": "images", "vmid": vmid})
        exigir(isinstance(lista, list) and all(isinstance(item, dict) for item in lista),
               "Resposta inesperada ao consultar o storage de scsi0.")
        imagens = {item.get("volid"): item for item in lista if numero_api(item.get("vmid")) == vmid}
        disco = imagens.get(raiz, {})
        tamanho = numero_api(disco.get("size"))
        exigir(tamanho is not None and tamanho > 0,
               "O storage não confirmou a propriedade e o tamanho exato de scsi0. Revise o volume e as ACLs.")
        if vmid == self.id:
            exigir(cloud_init in imagens and not disco.get("parent"),
                   "O storage não confirmou volumes próprios de um clone completo. Revise scsi0 e Cloud-Init.")
        exigir(tamanho <= self.tamanho,
               "scsi0 é maior que vm_disk_gib. Ajuste o inventário ao tamanho atual ou a um valor maior.")
        return tamanho

    def clonar(self, recursos):
        modelo = recursos.get(self.modelo_id, {})
        exigir(modelo.get("type") == "qemu" and modelo.get("node") == self.node,
               "O template QEMU precisa estar em pve_node e visível para o token.")
        vm_modelo = f"{self.no}/qemu/{self.modelo_id}"
        config = self.configuracao_atual(vm_modelo)
        exigir(habilitado(config.get("template")) and self.estado(vm_modelo) == "stopped",
               "pve_template_id deve apontar para um template QEMU desligado.")
        exigir(not any(habilitado(config.get(campo)) for campo in ("onboot", "autostart")),
               "Desative onboot e autostart no template antes de clonar.")
        self.ajustes(config | {"description": self.preparando}, nic_net0(config))
        tamanho = self.discos_verificados(config, self.modelo_id)
        vmid_livre = self.api.chamar("GET", "cluster/nextid", "confirmar que o VMID está livre", consulta={"vmid": self.id})
        exigir(str(vmid_livre) == str(self.id), "O Proxmox não confirmou que o VMID está livre. Revise o inventário.")
        self.escrever("POST", f"{vm_modelo}/clone", "clonar template", {
            "newid": self.id, "name": self.nome, "description": self.preparando, "full": 1, "storage": self.storage,
        }, tarefa=True)
        if self.check_mode:
            self.acoes.append("configurar VM")
            if tamanho < self.tamanho:
                self.acoes.append("expandir scsi0")
            self.acoes.extend(("preparar Cloud-Init", "registrar VM preparada"))
            if self.params["pve_start"]:
                self.acoes.append("ligar VM")

    def inspecionar(self):
        config = self.configuracao_atual(self.vm)
        exigir(config.get("name") == self.nome and config.get("description") in (self.preparando, self.pronta)
               and not habilitado(config.get("template")),
               "VMID ocupado por uma VM sem a marca de gestão esperada ou com identidade divergente. Revise o inventário.")
        estado = self.estado(self.vm)
        exigir(config["description"] == self.pronta or estado == "stopped",
               "Clone ainda em preparação está ligado. Investigue o boot externo antes de prosseguir.")
        tamanho = self.discos_verificados(config, self.id)
        rede = nic_net0(config)
        return config, estado, tamanho, rede

    def ajustes(self, config, rede):
        rede_alvo = rede.copy()
        rede_alvo.update(bridge=self.params["vm_bridge"], firewall="1")
        rede_alvo.pop("link_down", None)
        vlan = self.params["vm_vlan"]
        if vlan is None:
            rede_alvo.pop("tag", None)
        else:
            rede_alvo["tag"] = str(vlan)
        chave_atual = unquote(config.get("sshkeys", "")).strip()
        if len(chave_atual.splitlines()) == 1:
            chave_atual = " ".join(chave_atual.split()[:2])
        ip_atual = mapa_propriedades(config["ipconfig0"]) if "ipconfig0" in config else {}
        sensiveis = {}
        if {k: v for k, v in rede.items() if k != "link_down" or habilitado(v)} != rede_alvo:
            modelo, mac = rede_alvo.pop("model"), rede_alvo.pop("macaddr")
            sensiveis["net0"] = ",".join([f"{modelo}={mac}"] + [f"{k}={v}" for k, v in rede_alvo.items()])
        if ip_atual != mapa_propriedades(self.ipconfig):
            sensiveis["ipconfig0"] = self.ipconfig
        if config.get("ciuser") != self.params["vm_user"]:
            sensiveis["ciuser"] = self.params["vm_user"]
        if chave_atual != self.chave:
            # Este campo requer percent-encoding dentro do próprio formulário HTTP.
            sensiveis["sshkeys"] = quote(self.chave, safe="")
        if habilitado(config.get("ciupgrade", 1)):
            sensiveis["ciupgrade"] = 0
        exigir(not sensiveis or config["description"] == self.preparando,
               "Rede ou Cloud-Init divergiram após a preparação. Revise manualmente o guest e o inventário antes de reaplicar.")

        memoria = self.params["vm_memory_mib"]
        exigir(str(config.get("balloon", 0)).isdigit() and int(config.get("balloon", 0)) <= memoria,
               "O limite de ballooning é incompatível com vm_memory_mib. Revise a memória da VM ou do template.")
        ajustes = dict(sensiveis)
        for campo, valor, padrao in (("cores", self.params["vm_cores"], 1), ("sockets", 1, 1),
                                    ("onboot", 0, 0), ("autostart", 0, 0)):
            if str(config.get(campo, padrao)) != str(valor):
                ajustes[campo] = valor
        if mapa_propriedades(str(config.get("memory", 512)), "current") != {"current": str(memoria)}:
            ajustes["memory"] = memoria
        if mapa_propriedades(config.get("cpu", "kvm64"), "cputype") != {"cputype": self.params["vm_cpu"]}:
            ajustes["cpu"] = self.params["vm_cpu"]
        if "vcpus" in config and str(config["vcpus"]) not in ("0", str(self.params["vm_cores"])):
            ajustes["delete"] = "vcpus"
        return ajustes

    def escrever(self, metodo, rota, operacao, dados=None, *, tarefa=False):
        if self.check_mode:
            self.acoes.append(operacao)
            return
        resposta = self.api.chamar(metodo, rota, operacao, dados=dados)
        # Uma tarefa aceita pode ter alterado a VM mesmo que o UPID falhe depois.
        self.acoes.append(operacao)
        if tarefa:
            self.aguardar_tarefa(resposta, operacao)
        else:
            exigir(resposta is None, f"Resposta inesperada ao {operacao}. Verifique o estado no Proxmox.")

    def aguardar_tarefa(self, upid, operacao):
        exigir(isinstance(upid, str) and upid.startswith(f"UPID:{self.node}:") and upid.endswith(":"),
               f"Proxmox não retornou um identificador de tarefa válido ao {operacao}.")
        rota = f"{self.no}/tasks/{quote(upid, safe='')}/status"
        limite = time.monotonic() + TEMPO_TAREFA
        while time.monotonic() < limite:
            estado = self.api.chamar("GET", rota, f"acompanhar a tarefa para {operacao}")
            exigir(isinstance(estado, dict) and estado.get("status") in ("running", "stopped"),
                   f"Resposta inesperada para a tarefa de {operacao}. Consulte as tarefas no Proxmox.")
            if estado["status"] == "stopped":
                exigir(estado.get("exitstatus") == "OK",
                       f"A tarefa de {operacao} falhou. Consulte o histórico de tarefas no Proxmox e reaplique após corrigir.")
                return
            time.sleep(2)
        raise ErroProvisionamento(f"Tempo limite ao {operacao}. Aguarde a tarefa no Proxmox antes de reaplicar.")

    def executar(self):
        permissoes = self.api.chamar("GET", "access/permissions", "verificar a visibilidade do cluster",
                                     consulta={"path": "/vms"})
        exigir(isinstance(permissoes, dict) and isinstance(permissoes.get("/vms"), dict)
               and permissoes["/vms"].get("VM.Audit") == 1,
               "O token precisa de VM.Audit propagado em /vms para detectar colisões no cluster.")
        recursos = self.recursos()
        existente = recursos.get(self.id)
        if existente is None:
            self.clonar(recursos)
            if self.check_mode:
                return
        else:
            exigir(existente.get("node") == self.node and existente.get("type") == "qemu",
                   "VMID ocupado por um contêiner ou por uma VM em outro nó. Corrija o inventário.")

        config, estado, tamanho, rede = self.inspecionar()
        ajustes = self.ajustes(config, rede)
        aumentar = tamanho < self.tamanho
        preparando = config["description"] == self.preparando
        exigir(estado == "stopped" or not (ajustes or aumentar),
               "A VM ligada tem divergências de hardware ou autostart. Desligue-a em uma janela aprovada e reaplique.")
        if ajustes:
            self.escrever("PUT", f"{self.vm}/config", "configurar VM", ajustes | {"digest": config["digest"]})
            if not self.check_mode:
                config, estado, tamanho, rede = self.inspecionar()
                aumentar = tamanho < self.tamanho
                exigir(estado == "stopped" and not self.ajustes(config, rede),
                       "A configuração aplicada diverge do inventário. Revise a VM no Proxmox antes de continuar.")
        if aumentar:
            self.escrever("PUT", f"{self.vm}/resize", "expandir scsi0", {
                "disk": "scsi0", "size": f"{self.params['vm_disk_gib']}G", "digest": config["digest"],
            }, tarefa=True)
        if (aumentar or preparando) and not self.check_mode:
            config, estado, tamanho, rede = self.inspecionar()
            exigir(estado == "stopped" and tamanho == self.tamanho and not self.ajustes(config, rede),
                   "A VM ainda diverge da configuração desejada. Revise o tamanho de scsi0 e o estado no Proxmox.")
        if preparando:
            self.escrever("PUT", f"{self.vm}/cloudinit", "preparar Cloud-Init", dados={})
            if not self.check_mode:
                config, estado, tamanho, rede = self.inspecionar()
                exigir(estado == "stopped" and tamanho == self.tamanho and not self.ajustes(config, rede),
                       "A configuração mudou durante o preparo do Cloud-Init. Revise a VM antes de continuar.")
            self.escrever("PUT", f"{self.vm}/config", "registrar VM preparada", {
                "description": self.pronta, "digest": config["digest"],
            })
        if self.params["pve_start"] and estado == "stopped":
            if not self.check_mode:
                self.recursos()
                config, estado, tamanho, rede = self.inspecionar()
                exigir(config["description"] == self.pronta and estado == "stopped"
                       and tamanho == self.tamanho and not self.ajustes(config, rede),
                       "A VM mudou antes do start. Revise o estado, a configuração e o isolamento antes de reaplicar.")
            self.escrever("POST", f"{self.vm}/status/start", "ligar VM", dados={}, tarefa=True)
            if not self.check_mode:
                exigir(self.estado(self.vm) == "running", "O Proxmox não confirmou a VM ligada após o start.")


def main():
    from ansible.module_utils.basic import AnsibleModule

    obrigatorios = ("pve_url", "pve_node", "pve_template_id", "pve_storage", "pve_pubkey_file",
                    "vm_name", "vm_user", "vm_id", "vm_cores", "vm_memory_mib", "vm_disk_gib", "vm_bridge", "vm_ipconfig")
    opcoes = {campo: {"type": "str", "required": True} for campo in obrigatorios}
    for campo in ("pve_template_id", "vm_id", "vm_cores", "vm_memory_mib", "vm_disk_gib"):
        opcoes[campo]["type"] = "raw"
    opcoes.update(pve_ca_path={"type": "str"}, vm_vlan={"type": "raw"}, vm_cpu={"type": "str", "default": "host"},
                  pve_start={"type": "raw", "default": False}, pve_isolation_confirmed={"type": "raw", "default": False})
    modulo = AnsibleModule(argument_spec=opcoes, supports_check_mode=True)
    params = modulo.params
    acoes = []
    try:
        validar_entrada(params)
        chave = ler_chave_publica(params["pve_pubkey_file"])
        api = ProxmoxAPI(params["pve_url"], params["pve_ca_path"], os.environ.get("PVE_API_TOKEN", ""))
        provisionador = Provisionador(api, params, chave, modulo.check_mode)
        acoes = provisionador.acoes
        provisionador.executar()
    except ErroProvisionamento as erro:
        modulo.fail_json(msg=str(erro), changed=bool(acoes), acoes=acoes)
    modulo.exit_json(changed=bool(acoes), acoes=acoes, vm_id=params["vm_id"])


if __name__ == "__main__":
    main()
