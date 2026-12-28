#!/usr/bin/env python3
"""Run an optional capacity check for new VMs on a Proxmox node with LVM-thin storage.

This check reads data only from the node where it runs. Use the validate playbook
to estimate capacity from the inventory on the controller. The output omits
names, VM IDs, keys, and raw API responses.
"""

import argparse
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

MIB = 1024**2
GIB = 1024**3


def consultar(*comando):
    resposta = subprocess.run(comando, check=True, capture_output=True, text=True, timeout=20,
                              env={**os.environ, "LC_ALL": "C"})
    return json.loads(resposta.stdout)


def positivo(valor):
    if not re.fullmatch("[0-9]+", str(valor)) or int(valor) <= 0:
        raise ValueError("esperado um inteiro positivo")
    return int(valor)


def reservas(recursos, no):
    """Sum the RAM reserved by all guests, including stopped guests. Skip templates."""
    total = 0
    for vm in recursos:
        if vm["node"] != no or vm.get("template", 0) in (1, "1"):
            continue
        if vm["type"] not in ("qemu", "lxc"):
            raise ValueError("tipo de convidado desconhecido")
        total += math.ceil(positivo(vm["maxmem"]) / MIB)
    return total


def dados_pool(config, volumes, disco_gib):
    if config["type"] != "lvmthin":
        raise ValueError("a medição de disco exige storage LVM-thin")
    candidatos = [
        v for v in volumes
        if v["vg_name"] == config["vgname"] and v["lv_name"] == config["thinpool"]
    ]
    if len(candidatos) != 1:
        raise ValueError("thin pool ausente ou ambíguo")
    pool = candidatos[0]
    tamanho = float(pool["lv_size"]) / GIB
    dados = float(pool["data_percent"])
    meta = float(pool["metadata_percent"])
    if not (math.isfinite(tamanho) and tamanho > 0 and 0 <= dados <= 100 and 0 <= meta <= 100):
        raise ValueError("medição de LVM inválida")
    return dados, meta, dados + 100 * disco_gib / tamanho


def medir(no, storage, disco_gib):
    if socket.gethostname().split(".")[0] != no or not Path("/etc/pve").is_dir():
        raise ValueError("execute no próprio nó Proxmox indicado")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", storage):
        raise ValueError("identificador de storage inválido")
    memoria = {}
    for linha in Path("/proc/meminfo").read_text().splitlines():
        campo, valor = linha.split(":", 1)
        if campo in ("MemTotal", "MemAvailable"):
            memoria[campo] = positivo(valor.split()[0]) // 1024
    recursos = consultar("pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json")
    config = consultar("pvesh", "get", f"/storage/{storage}", "--output-format", "json")
    volumes = consultar("lvs", "--reportformat", "json", "--units", "b", "--nosuffix",
                        "-o", "vg_name,lv_name,lv_size,data_percent,metadata_percent")
    pool = dados_pool(config, volumes["report"][0]["lv"], disco_gib)
    return memoria["MemTotal"], reservas(recursos, no), memoria["MemAvailable"], pool


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True, help="short hostname of the local node")
    parser.add_argument("--storage", required=True, help="LVM-thin storage ID")
    parser.add_argument("--memory-mib", type=positivo, required=True, help="combined RAM limit for the new VMs")
    parser.add_argument("--disk-gib", type=positivo, required=True, help="combined disk size for the new VMs")
    parser.add_argument("--reserve-mib", type=positivo, default=2560, help="total RAM reserved for the host")
    parser.add_argument("--margin-mib", type=positivo, default=512, help="headroom to keep in available RAM")
    parser.add_argument("--pool-percent", type=positivo, default=80, help="usage limit for both pool data and metadata")
    args = parser.parse_args(argv)
    if args.pool_percent > 100:
        parser.error("--pool-percent deve ser entre 1 e 100")
    try:
        total, comprometido, livre, (dados, meta, futuro) = medir(args.node, args.storage, args.disk_gib)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        print("Triagem inconclusiva. Confira o nó, permissões, inventário e LVM-thin.", file=sys.stderr)
        return 2
    saldo = min(total - comprometido - args.reserve_mib, livre - args.margin_mib) - args.memory_mib
    print(f"RAM em MiB | total {total} | reservada por convidados {comprometido} | disponível {livre}")
    print(f"Saldo após novos limites e margens = {saldo:+d} MiB")
    print(f"Pool | dados {dados:.1f}% | metadados {meta:.1f}% | dados projetados {futuro:.1f}%")
    if saldo < 0 or max(meta, futuro) >= args.pool_percent:
        print("Rever capacidade antes de prosseguir.")
        return 1
    print("Triagem favorável. Confira picos de carga, backups e isolamento.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
