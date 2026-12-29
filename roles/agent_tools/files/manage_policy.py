"""Inspect and reconcile the Homelab-managed T3 Connect machine policy safely."""

import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import subprocess
import sys
import time


MAX_POLICY_BYTES = 65536
ROLE_POLICY_MODE = 0o644
F_SETLEASE = 1024
F_GETLEASE = 1025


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


def parse_strict_json(raw):
    text = raw.decode("utf-8")
    return json.loads(text, object_pairs_hook=reject_duplicate_keys)


def read_bounded_fd(fd, *, max_bytes=MAX_POLICY_BYTES):
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("not a regular file")
    if st.st_size > max_bytes:
        raise ValueError("file too large")
    os.lseek(fd, 0, os.SEEK_SET)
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
    return b"".join(chunks), st


def read_bounded_regular_file(name, *, dir_fd=None, max_bytes=MAX_POLICY_BYTES):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=dir_fd)
    try:
        return read_bounded_fd(fd, max_bytes=max_bytes)
    finally:
        os.close(fd)


def verify_ancestor_stat(st, owner_uid, *, is_target_parent=False):
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("not a directory")
    if is_target_parent:
        if st.st_uid != owner_uid or (st.st_mode & 0o022) or not (st.st_mode & 0o001):
            raise ValueError("unsafe or non-traversable target policy directory")
        return
    if owner_uid == 0:
        if st.st_uid != 0 or (st.st_mode & 0o022) or not (st.st_mode & 0o001):
            raise ValueError("unsafe ancestor directory")
        return
    # Non-root test mode permits root-owned sticky directories (e.g. /tmp) above the target parent.
    if st.st_uid not in (0, owner_uid):
        raise ValueError("unexpected ancestor directory owner")
    if st.st_mode & 0o022:
        if not (st.st_uid == 0 and (st.st_mode & stat.S_ISVTX)):
            raise ValueError("writable ancestor directory")


def open_trusted_parent(policy_path, owner_uid, *, create=False, check_only=False, _before_mkdir=None):
    """Walk every ancestor from '/' with O_NOFOLLOW and verify owner and permissions.

    Returns (dir_fd, created_dir). When the target directory does not exist and
    is not created (or check_only is True), returns (None, create).
    """
    parts = Path(policy_path).parts
    if len(parts) < 2 or parts[0] != "/":
        raise ValueError("policy path must be absolute")

    parent_parts = parts[1:-1]
    cur_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    created_dir = False
    try:
        verify_ancestor_stat(os.fstat(cur_fd), owner_uid, is_target_parent=(len(parent_parts) == 0))
        for idx, part in enumerate(parent_parts):
            is_last = idx == len(parent_parts) - 1
            try:
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
            except FileNotFoundError:
                if not create or check_only:
                    os.close(cur_fd)
                    return None, create
                if _before_mkdir is not None:
                    _before_mkdir()
                just_created = False
                try:
                    os.mkdir(part, 0o755, dir_fd=cur_fd)
                    just_created = True
                    created_dir = True
                except FileExistsError:
                    pass
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
                if just_created:
                    st_new = os.fstat(next_fd)
                    if st_new.st_uid == owner_uid and (st_new.st_mode & 0o7777) != 0o755:
                        os.fchmod(next_fd, 0o755)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError("unsafe policy directory") from exc
                raise
            os.close(cur_fd)
            cur_fd = next_fd
            verify_ancestor_stat(os.fstat(cur_fd), owner_uid, is_target_parent=is_last)
        return cur_fd, created_dir
    except Exception:
        os.close(cur_fd)
        raise


def matching_temp_links(dir_fd, target_name, target_st, expected_obj, owner_uid):
    """Return .<target>.tmp.* filenames in dir_fd that are role-owned temp hard links to target_st."""
    prefix = f".{target_name}.tmp."
    matches = []
    for entry in os.listdir(dir_fd):
        if not entry.startswith(prefix):
            continue
        try:
            lstat_res = os.lstat(entry, dir_fd=dir_fd)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(lstat_res.st_mode) or not stat.S_ISREG(lstat_res.st_mode):
            continue
        if lstat_res.st_dev != target_st.st_dev or lstat_res.st_ino != target_st.st_ino:
            continue
        try:
            raw, st = read_bounded_regular_file(entry, dir_fd=dir_fd)
        except (OSError, ValueError):
            continue
        if st.st_uid == owner_uid and (st.st_mode & 0o7777) == ROLE_POLICY_MODE:
            try:
                if strict_equal(parse_strict_json(raw), expected_obj):
                    matches.append(entry)
            except (UnicodeDecodeError, ValueError):
                pass
    return matches


def classify_policy_fd(fd, expected_obj, owner_uid, *, allow_extra_links=0):
    try:
        raw, st = read_bounded_fd(fd)
    except (OSError, ValueError):
        return "invalid", None, None
    if (
        st.st_uid != owner_uid
        or (st.st_mode & 0o7777) != ROLE_POLICY_MODE
        or st.st_nlink != 1 + allow_extra_links
    ):
        return "invalid", None, st
    try:
        parsed = parse_strict_json(raw)
    except (UnicodeDecodeError, ValueError):
        return "invalid", None, st
    if strict_equal(parsed, expected_obj):
        return "role_owned", raw, st
    return "external", None, st


def classify_policy_in_dir(dir_fd, name, expected_obj, owner_uid):
    """Classify policy file inside trusted dir_fd without leaking content."""
    try:
        lstat_res = os.lstat(name, dir_fd=dir_fd)
    except FileNotFoundError:
        return "absent", None, None, []

    if stat.S_ISLNK(lstat_res.st_mode) or not stat.S_ISREG(lstat_res.st_mode):
        return "invalid", None, lstat_res, []

    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return "invalid", None, lstat_res, []
    try:
        st_open = os.fstat(fd)
        stale_tmps = []
        if st_open.st_nlink > 1:
            stale_tmps = matching_temp_links(dir_fd, name, st_open, expected_obj, owner_uid)
        kind, raw, st = classify_policy_fd(
            fd, expected_obj, owner_uid, allow_extra_links=len(stale_tmps)
        )
        return kind, raw, st, stale_tmps
    finally:
        os.close(fd)


def has_staged_removals(dir_fd, target_name):
    prefix = f".{target_name}.removing."
    return any(entry.startswith(prefix) for entry in os.listdir(dir_fd))


def fail_policy(kind, policy_path):
    if kind == "external":
        sys.exit(
            f"Existe uma política externa em {policy_path}. "
            "Preservada sem alterações; revise ou remova-a manualmente antes de continuar."
        )
    if kind == "unsafe_dir":
        sys.exit(
            f"O diretório da política em {policy_path.parent} é inseguro ou inacessível ao usuário do serviço "
            "(link simbólico, proprietário inesperado, gravável por grupo/outros ou sem permissão de travessia)."
        )
    if kind == "staged_leftover":
        sys.exit(
            f"Foi encontrado um arquivo temporário de remoção interrompida em {policy_path.parent}. "
            "Revise ou restaure a política manualmente antes de continuar."
        )
    if kind == "busy":
        sys.exit(
            f"A política em {policy_path} está aberta ou em modificação por outro processo. "
            "Preservada sem alterações; tente novamente após concluir a edição."
        )
    sys.exit(
        f"Existe uma entrada não regular, ilegível ou inválida em {policy_path}. "
        "Preservada sem alterações; revise ou remova-a manualmente antes de continuar."
    )


def inspect_policy(policy_path, expected_json, owner_uid):
    expected_obj = parse_strict_json(expected_json.encode("utf-8"))
    try:
        dir_fd, _ = open_trusted_parent(policy_path, owner_uid, create=False, check_only=True)
    except ValueError:
        fail_policy("unsafe_dir", policy_path)
    if dir_fd is None:
        return {"status": "absent", "changed": False}
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_SH)
        if has_staged_removals(dir_fd, policy_path.name):
            fail_policy("staged_leftover", policy_path)
        kind, _, _, _ = classify_policy_in_dir(dir_fd, policy_path.name, expected_obj, owner_uid)
    finally:
        os.close(dir_fd)
    if kind in ("absent", "role_owned"):
        return {"status": kind, "changed": False}
    fail_policy(kind, policy_path)


def restore_staged_entry(dir_fd, staging_name, target_name):
    """Best-effort non-destructive restore of an unexpectedly swapped entry."""
    try:
        st = os.lstat(staging_name, dir_fd=dir_fd)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        try:
            os.lstat(target_name, dir_fd=dir_fd)
        except FileNotFoundError:
            try:
                os.rename(staging_name, target_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            except OSError:
                pass
        return
    try:
        os.link(
            staging_name,
            target_name,
            src_dir_fd=dir_fd,
            dst_dir_fd=dir_fd,
            follow_symlinks=False,
        )
    except OSError:
        # Target already exists again or link failed; keep staging_name intact rather than losing it.
        return
    try:
        os.unlink(staging_name, dir_fd=dir_fd)
    except OSError:
        pass


def ensure_absent(
    policy_path, expected_json, owner_uid, *, check_only=False, _before_mutate=None, _after_lease=None
):
    expected_obj = parse_strict_json(expected_json.encode("utf-8"))
    try:
        dir_fd, _ = open_trusted_parent(policy_path, owner_uid, create=False, check_only=True)
    except ValueError:
        fail_policy("unsafe_dir", policy_path)
    if dir_fd is None:
        return {"status": "absent", "changed": False}
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_SH if check_only else fcntl.LOCK_EX)
        if has_staged_removals(dir_fd, policy_path.name):
            fail_policy("staged_leftover", policy_path)
        kind, _, st_before, stale_tmps = classify_policy_in_dir(
            dir_fd, policy_path.name, expected_obj, owner_uid
        )
        if kind == "absent":
            return {"status": "absent", "changed": False}
        if kind != "role_owned":
            fail_policy(kind, policy_path)
        if check_only:
            return {"status": "would_remove", "changed": True}
        for stale_tmp in stale_tmps:
            try:
                os.unlink(stale_tmp, dir_fd=dir_fd)
            except FileNotFoundError:
                pass
        if _before_mutate is not None:
            _before_mutate()

        staging_name = f".{policy_path.name}.removing.{os.getpid()}.{secrets.token_hex(8)}"
        try:
            os.rename(policy_path.name, staging_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except FileNotFoundError:
            return {"status": "absent", "changed": False}

        # Hold an exclusive write lease on the staged inode so no concurrent open fd
        # can modify it in place between final classification and unlink.
        staging_fd = None
        lease_held = False
        lease_broken = False
        prev_sigio = None

        def on_lease_break(_signum, _frame):
            nonlocal lease_broken
            lease_broken = True

        try:
            st_lstat = os.lstat(staging_name, dir_fd=dir_fd)
            if stat.S_ISLNK(st_lstat.st_mode) or not stat.S_ISREG(st_lstat.st_mode):
                restore_staged_entry(dir_fd, staging_name, policy_path.name)
                fail_policy("invalid", policy_path)
            staging_fd = os.open(
                staging_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd
            )
            st_open = os.fstat(staging_fd)
            same_inode = (
                st_before is not None
                and st_before.st_dev == st_open.st_dev
                and st_before.st_ino == st_open.st_ino
                and st_open.st_nlink == 1
            )
            if not same_inode:
                os.close(staging_fd)
                staging_fd = None
                restore_staged_entry(dir_fd, staging_name, policy_path.name)
                fail_policy("external", policy_path)
            prev_sigio = signal.signal(signal.SIGIO, on_lease_break)
            try:
                fcntl.fcntl(staging_fd, F_SETLEASE, fcntl.F_WRLCK)
                lease_held = True
            except BlockingIOError:
                os.close(staging_fd)
                staging_fd = None
                restore_staged_entry(dir_fd, staging_name, policy_path.name)
                fail_policy("busy", policy_path)
            if _after_lease is not None:
                _after_lease(policy_path.parent / staging_name)
            kind_after, _, _ = classify_policy_fd(staging_fd, expected_obj, owner_uid)
            if lease_broken or fcntl.fcntl(staging_fd, F_GETLEASE) != fcntl.F_WRLCK:
                fcntl.fcntl(staging_fd, F_SETLEASE, fcntl.F_UNLCK)
                lease_held = False
                os.close(staging_fd)
                staging_fd = None
                restore_staged_entry(dir_fd, staging_name, policy_path.name)
                fail_policy("busy", policy_path)
            if kind_after != "role_owned":
                fcntl.fcntl(staging_fd, F_SETLEASE, fcntl.F_UNLCK)
                lease_held = False
                os.close(staging_fd)
                staging_fd = None
                restore_staged_entry(dir_fd, staging_name, policy_path.name)
                fail_policy("external" if kind_after == "external" else "invalid", policy_path)
            os.unlink(staging_name, dir_fd=dir_fd)
        except BaseException:
            if lease_held and staging_fd is not None:
                try:
                    fcntl.fcntl(staging_fd, F_SETLEASE, fcntl.F_UNLCK)
                except OSError:
                    pass
                lease_held = False
            if staging_fd is not None:
                os.close(staging_fd)
                staging_fd = None
            restore_staged_entry(dir_fd, staging_name, policy_path.name)
            raise
        finally:
            if lease_held and staging_fd is not None:
                try:
                    fcntl.fcntl(staging_fd, F_SETLEASE, fcntl.F_UNLCK)
                except OSError:
                    pass
            if staging_fd is not None:
                os.close(staging_fd)
            if prev_sigio is not None:
                signal.signal(signal.SIGIO, prev_sigio)
        return {"status": "removed", "changed": True}
    finally:
        os.close(dir_fd)


def ensure_present(
    policy_path, expected_json, owner_uid, *, check_only=False, _before_mutate=None, _before_mkdir=None
):
    expected_obj = parse_strict_json(expected_json.encode("utf-8"))
    canonical = (json.dumps(expected_obj, indent=4, sort_keys=True) + "\n").encode("utf-8")
    try:
        dir_fd, created_dir = open_trusted_parent(
            policy_path, owner_uid, create=True, check_only=check_only, _before_mkdir=_before_mkdir
        )
    except ValueError:
        fail_policy("unsafe_dir", policy_path)

    if dir_fd is None:
        return {"status": "would_create", "changed": True}

    try:
        fcntl.flock(dir_fd, fcntl.LOCK_SH if check_only else fcntl.LOCK_EX)
        if has_staged_removals(dir_fd, policy_path.name):
            fail_policy("staged_leftover", policy_path)
        kind, _, _, stale_tmps = classify_policy_in_dir(
            dir_fd, policy_path.name, expected_obj, owner_uid
        )
        if kind == "role_owned":
            if stale_tmps:
                if check_only:
                    return {"status": "would_cleanup", "changed": True}
                for stale_tmp in stale_tmps:
                    try:
                        os.unlink(stale_tmp, dir_fd=dir_fd)
                    except FileNotFoundError:
                        pass
                return {"status": "cleaned", "changed": True}
            return {"status": "unchanged", "changed": created_dir}
        if kind != "absent":
            fail_policy(kind, policy_path)
        if check_only:
            return {"status": "would_write", "changed": True}

        tmp_name = f".{policy_path.name}.tmp.{os.getpid()}.{secrets.token_hex(8)}"
        fd = os.open(
            tmp_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            ROLE_POLICY_MODE,
            dir_fd=dir_fd,
        )
        try:
            view = memoryview(canonical)
            written = 0
            while written < len(canonical):
                written += os.write(fd, view[written:])
            os.fchmod(fd, ROLE_POLICY_MODE)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        os.close(fd)

        try:
            if _before_mutate is not None:
                _before_mutate()
            # Atomic exclusive link: fails with EEXIST if any concurrent file appeared.
            os.link(
                tmp_name,
                policy_path.name,
                src_dir_fd=dir_fd,
                dst_dir_fd=dir_fd,
                follow_symlinks=False,
            )
        except FileExistsError:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            kind_now, _, _, _ = classify_policy_in_dir(
                dir_fd, policy_path.name, expected_obj, owner_uid
            )
            if kind_now == "role_owned":
                return {"status": "unchanged", "changed": created_dir}
            fail_policy(kind_now, policy_path)
        except BaseException:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        try:
            os.unlink(tmp_name, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        return {"status": "written", "changed": True}
    finally:
        os.close(dir_fd)


def query_service_state(systemctl_bin, state_path):
    proc = subprocess.run(
        [
            systemctl_bin,
            "--user",
            "show",
            "--property=ActiveState",
            "--property=MainPID",
            "t3code.service",
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if proc.returncode != 0:
        if not os.path.lexists(state_path):
            return "inactive", 0
        sys.exit("Não foi possível consultar o estado do t3code.service.")

    props = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            props[key] = value
    active_state = props.get("ActiveState", "")
    try:
        pid = int(props.get("MainPID", "0"))
    except ValueError:
        pid = 0
    return active_state, pid


def check_runtime_drift(
    state_path,
    policy_path,
    expected_json,
    connect_enabled,
    systemctl_bin,
    *,
    startup_timeout=10.0,
    poll_interval=0.25,
):
    """Return 'inactive', 'aligned', or 'drift' for the active t3code.service.

    Because t3code.service uses Type=simple, systemd reports ActiveState=active
    before T3 finishes publishing server-runtime.json. Give the active MainPID a
    short window to publish its runtime record while returning immediately once
    that PID's state is present (aligned or diverged).
    """
    fingerprint = hashlib.sha256(expected_json.encode("utf-8")).hexdigest()[:12]
    deadline = time.monotonic() + max(0.0, startup_timeout)

    while True:
        active_state, pid = query_service_state(systemctl_bin, state_path)
        if active_state != "active":
            return "inactive"

        if pid > 0:
            try:
                raw, _ = read_bounded_regular_file(str(state_path))
                state = parse_strict_json(raw)
            except (OSError, UnicodeDecodeError, ValueError):
                state = None

            if isinstance(state, dict) and type(state.get("pid")) is int and state["pid"] == pid:
                if connect_enabled:
                    if "managedPolicy" in state and state["managedPolicy"] is None:
                        return "aligned"
                    return "drift"

                policy = state.get("managedPolicy")
                if (
                    state.get("connectTunnel") is None
                    and isinstance(policy, dict)
                    and policy.get("source") == str(policy_path)
                    and policy.get("fingerprint") == fingerprint
                ):
                    return "aligned"
                return "drift"

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "drift"
        time.sleep(min(poll_interval, remaining))


def main(argv):
    if not argv:
        sys.exit("Modo de operação ausente.")
    action = argv[0]
    try:
        if action == "inspect":
            policy_file, policy_json, owner_uid = argv[1:]
            result = inspect_policy(Path(policy_file), policy_json, int(owner_uid))
            print(json.dumps(result))
            return
        if action in ("ensure-absent", "ensure-present"):
            policy_file, policy_json, owner_uid, mode = argv[1:]
            if mode not in ("check", "apply"):
                sys.exit("Modo inválido: use check ou apply.")
            fn = ensure_absent if action == "ensure-absent" else ensure_present
            result = fn(Path(policy_file), policy_json, int(owner_uid), check_only=(mode == "check"))
            print(json.dumps(result))
            return
        if action == "runtime-drift":
            state_file, policy_file, policy_json, connect_flag, systemctl_bin = argv[1:]
            if connect_flag not in ("true", "false"):
                sys.exit("O indicador de T3 Connect deve ser true ou false.")
            print(
                check_runtime_drift(
                    Path(state_file),
                    Path(policy_file),
                    policy_json,
                    connect_flag == "true",
                    systemctl_bin,
                )
            )
            return
        sys.exit(f"Ação não suportada: {action}")
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("Não foi possível inspecionar ou conciliar a política de máquina do T3.")


if __name__ == "__main__":
    main(sys.argv[1:])
