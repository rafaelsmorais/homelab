"""Inspect T3's live unit and listener without requesting pairing credentials."""

import hashlib
import http.client
import json
from pathlib import Path
import subprocess
import sys
import time


HOST = "127.0.0.1"
PORT = 3773


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_listener(rows):
    if not rows:
        return False
    if len(rows) != 1 or rows[0].split()[3] != f"{HOST}:{PORT}":
        sys.exit("A porta 3773 deve escutar exclusivamente em 127.0.0.1.")
    return True


def verify_runtime(state, pid, version, policy_path, fingerprint):
    if (
        state.get("pid") != pid
        or state.get("serverVersion") != version
        or state.get("host") != HOST
        or state.get("port") != PORT
        or state.get("origin") != f"http://{HOST}:{PORT}"
        or state.get("privateNetworkOnly", False) is not False
        or state.get("connectTunnel") is not None
    ):
        return False
    policy = state.get("managedPolicy") or {}
    return policy.get("source") == str(policy_path) and policy.get("fingerprint") == fingerprint


def verify(state_path, executable, version, policy_path, expected_policy, path):
    if read_json(policy_path) != json.loads(expected_policy):
        sys.exit("A política de máquina do T3 deve desativar T3 Connect.")
    fingerprint = hashlib.sha256(expected_policy.encode()).hexdigest()[:12]
    expected_env = {
        b"PATH": path.encode(),
        b"T3CODE_HOST": HOST.encode(),
        b"T3CODE_PORT": str(PORT).encode(),
        b"T3CODE_LAN": b"false",
        b"T3CODE_TAILSCALE_SERVE": b"false",
    }
    deadline = time.monotonic() + 45
    problem = "O T3 não abriu a porta 3773 em 45 segundos."
    while time.monotonic() < deadline:
        sockets = subprocess.check_output(
            ["/usr/bin/ss", "-H", "-ltnp", "sport = :3773"], text=True, timeout=5
        ).splitlines()
        if check_listener(sockets):
            main_pid = subprocess.check_output(
                ["/usr/bin/systemctl", "--user", "show", "--property=MainPID", "--value", "t3code.service"],
                text=True,
                timeout=5,
            )
            pid = int(main_pid)
            process = Path("/proc") / str(pid)
            if pid > 0 and f"pid={pid}," in sockets[0]:
                try:
                    problem = "A configuração em execução diverge da unidade ou da política do T3."
                    env = dict(
                        item.split(b"=", 1)
                        for item in (process / "environ").read_bytes().split(b"\0")
                        if b"=" in item
                    )
                    if (
                        executable.samefile(process / "exe")
                        and all(env.get(key) == value for key, value in expected_env.items())
                        and verify_runtime(read_json(state_path), pid, version, policy_path, fingerprint)
                    ):
                        problem = "O T3 não respondeu com HTTP 200 em 127.0.0.1:3773."
                        connection = http.client.HTTPConnection(HOST, PORT, timeout=2)
                        try:
                            connection.request("GET", "/")
                            if connection.getresponse().status == 200:
                                return
                        finally:
                            connection.close()
                except (OSError, http.client.HTTPException, json.JSONDecodeError):
                    pass
            else:
                problem = "A porta 3773 está ocupada por outro processo."
        time.sleep(0.5)
    sys.exit(problem)


if __name__ == "__main__":
    state, binary, release, policy_file, policy_json, service_path = sys.argv[1:]
    try:
        verify(Path(state), Path(binary), release, Path(policy_file), policy_json, service_path)
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("Não foi possível ler a política ou consultar o serviço T3.")
