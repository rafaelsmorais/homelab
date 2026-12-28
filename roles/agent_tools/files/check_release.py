"""Check executable content without running a provider or opening its profile."""

import hashlib
import json
import os
from pathlib import Path
import sys


def check_release(directory, executables, files, launcher_digest):
    if launcher_digest:
        executables = {**executables, "run": launcher_digest}
    for relative, expected in {**executables, **files}.items():
        path = directory / relative
        if not path.is_file():
            return f"Arquivo ausente na release ({relative})."
        if relative in executables and not os.access(path, os.X_OK):
            return f"Arquivo sem permissão de execução ({relative})."
        try:
            with path.open("rb") as data:
                digest = hashlib.file_digest(data, "sha256").hexdigest()
        except OSError:
            return f"Falha ao ler arquivo da release ({relative})."
        if digest != expected:
            return f"SHA-256 divergente na release ({relative})."
    return None


if __name__ == "__main__":
    executables, files, launcher, release = sys.argv[1:]
    problem = check_release(Path(release), json.loads(executables), json.loads(files), launcher)
    if problem:
        print(problem, file=sys.stderr)
        sys.exit(3)
