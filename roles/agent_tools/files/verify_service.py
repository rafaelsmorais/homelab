"""Inspect T3's live unit and listener without requesting pairing credentials."""

import errno
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time


HOST = "127.0.0.1"
PORT = 3773
MAX_JSON_BYTES = 65536
DOTTED_HOSTNAME = re.compile(
    r"\A[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+\Z"
)


def reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def strict_equal(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(strict_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(strict_equal(a, b) for a, b in zip(left, right))
    return left == right


def check_ancestor_symlinks(path):
    parts = Path(path).parts
    if not parts or parts[0] != "/":
        raise ValueError("path must be absolute")
    current = Path("/")
    for part in parts[1:-1]:
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            break
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ValueError("unsafe parent directory")


def read_bounded_json(path, *, max_bytes=MAX_JSON_BYTES, check_ancestors=False, lock_shared=False):
    if check_ancestors:
        check_ancestor_symlinks(path)
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    else:
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        if lock_shared:
            fcntl.flock(dir_fd, fcntl.LOCK_SH)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("not a regular file")
            if st.st_size > max_bytes:
                raise ValueError("file too large")
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, max_bytes + 1 - total)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("file too large")
            return json.loads(b"".join(chunks).decode("utf-8"), object_pairs_hook=reject_duplicate_keys)
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)


def check_listener(rows):
    if not rows:
        return False
    if len(rows) != 1 or rows[0].split()[3] != f"{HOST}:{PORT}":
        sys.exit("A porta 3773 deve escutar exclusivamente em 127.0.0.1.")
    return True


def valid_connect_tunnel(tunnel):
    if not isinstance(tunnel, dict):
        return False
    if set(tunnel) != {"pid", "hostname", "unreachable"}:
        return False
    pid = tunnel["pid"]
    hostname = tunnel["hostname"]
    unreachable = tunnel["unreachable"]
    return (
        type(pid) is int
        and pid > 0
        and isinstance(hostname, str)
        and len(hostname) <= 253
        and bool(DOTTED_HOSTNAME.fullmatch(hostname))
        and type(unreachable) is bool
    )


def verify_runtime(state, pid, version, policy_path, fingerprint, connect_enabled=False):
    if not isinstance(state, dict):
        return False
    if (
        type(state.get("pid")) is not int
        or state["pid"] != pid
        or state.get("serverVersion") != version
        or state.get("host") != HOST
        or type(state.get("port")) is not int
        or state["port"] != PORT
        or state.get("origin") != f"http://{HOST}:{PORT}"
        or state.get("privateNetworkOnly", False) is not False
    ):
        return False
    connect_tunnel = state.get("connectTunnel")
    if connect_enabled:
        if connect_tunnel is not None and not valid_connect_tunnel(connect_tunnel):
            return False
        return "managedPolicy" in state and state["managedPolicy"] is None
    if connect_tunnel is not None:
        return False
    policy = state.get("managedPolicy")
    return (
        isinstance(policy, dict)
        and policy.get("source") == str(policy_path)
        and policy.get("fingerprint") == fingerprint
    )


def verify_policy_file(policy_path, expected_policy, connect_enabled=False):
    try:
        check_ancestor_symlinks(policy_path)
    except ValueError:
        sys.exit("O diretório da política de máquina do T3 é inválido.")
    if connect_enabled:
        try:
            dir_fd = os.open(policy_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                sys.exit("O diretório da política de máquina do T3 é inválido.")
            raise
        try:
            fcntl.flock(dir_fd, fcntl.LOCK_SH)
            prefix = f".{policy_path.name}.removing."
            if any(entry.startswith(prefix) for entry in os.listdir(dir_fd)):
                sys.exit("Foi encontrado um arquivo temporário de remoção de política do T3.")
            try:
                os.lstat(policy_path.name, dir_fd=dir_fd)
            except FileNotFoundError:
                return None
            sys.exit("A política de máquina do T3 não deve existir quando T3 Connect está habilitado.")
        finally:
            os.close(dir_fd)

    expected_obj = json.loads(expected_policy, object_pairs_hook=reject_duplicate_keys)
    try:
        actual = read_bounded_json(policy_path, check_ancestors=True, lock_shared=True)
    except (OSError, UnicodeDecodeError, ValueError):
        sys.exit("A política de máquina do T3 deve desativar T3 Connect.")
    if not strict_equal(actual, expected_obj):
        sys.exit("A política de máquina do T3 deve desativar T3 Connect.")
    return hashlib.sha256(expected_policy.encode()).hexdigest()[:12]


def verify(state_path, executable, version, policy_path, expected_policy, path, connect_enabled=False):
    fingerprint = verify_policy_file(policy_path, expected_policy, connect_enabled)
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
                        and verify_runtime(
                            read_bounded_json(state_path),
                            pid,
                            version,
                            policy_path,
                            fingerprint,
                            connect_enabled,
                        )
                    ):
                        problem = "O T3 não respondeu com HTTP 200 em 127.0.0.1:3773."
                        connection = http.client.HTTPConnection(HOST, PORT, timeout=2)
                        try:
                            connection.request("GET", "/")
                            if connection.getresponse().status == 200:
                                return
                        finally:
                            connection.close()
                except (OSError, http.client.HTTPException, UnicodeDecodeError, ValueError):
                    pass
            else:
                problem = "A porta 3773 está ocupada por outro processo."
        time.sleep(0.5)
    sys.exit(problem)


if __name__ == "__main__":
    state, binary, release, policy_file, policy_json, service_path, connect_flag = sys.argv[1:]
    if connect_flag not in {"true", "false"}:
        sys.exit("O indicador de T3 Connect deve ser true ou false.")
    try:
        verify(
            Path(state),
            Path(binary),
            release,
            Path(policy_file),
            policy_json,
            service_path,
            connect_flag == "true",
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("Não foi possível ler a política ou consultar o serviço T3.")
