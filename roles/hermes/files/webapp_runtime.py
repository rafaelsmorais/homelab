"""Check Webapp ownership without opening a session or reading credentials."""

import os
from pathlib import Path
import subprocess
import sys


def safe_listener(rows, pid, *, require_active):
    if not rows:
        return not require_active
    if len(rows) != 1 or pid <= 0:
        return False
    fields = rows[0].split()
    return len(fields) >= 6 and fields[3] == "127.0.0.1:9120" and f"pid={pid}," in rows[0]


def inspect_runtime(unit_path, *, require_active):
    properties = subprocess.check_output(
        ["/usr/bin/systemctl", "--user", "show", unit_path.name,
         "--property=LoadState,FragmentPath,MainPID,ActiveState,UnitFileState"],
        text=True, timeout=10,
    )
    state = dict(line.split("=", 1) for line in properties.splitlines() if "=" in line)
    if state.get("LoadState") != "not-found":
        fragment = state.get("FragmentPath")
        if not fragment or not os.path.samefile(fragment, unit_path):
            sys.exit("An independent user unit already uses the Hermes Webapp service name.")
    pid = int(state.get("MainPID") or 0)
    if require_active and (state.get("ActiveState") != "active" or state.get("UnitFileState") != "enabled"):
        sys.exit("The managed Hermes Webapp must be active and enabled.")
    rows = subprocess.check_output(
        ["/usr/bin/ss", "-H", "-ltnp", "sport = :9120"], text=True, timeout=10,
    ).splitlines()
    if not safe_listener(rows, pid, require_active=require_active):
        sys.exit("Only the managed Hermes Webapp may listen on 127.0.0.1:9120.")


if __name__ == "__main__":
    try:
        inspect_runtime(Path(sys.argv[1]), require_active=sys.argv[2] == "verify")
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("Unable to verify Hermes Webapp unit and listener ownership.")
