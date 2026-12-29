#!/bin/bash
set -euo pipefail
umask 077

release=$1
version=$2
commit=$3
python_version=$4
edition=$5
shift 5
extras=()
if [[ $edition == webapp ]]; then
    extras=(--extra web)
fi

root=${release%/*}
# Isolate the installer from the user's curl, uv, and Python settings.
scratch=$(mktemp -d "$root/build.XXXXXXXX")
generation=
cleanup() {
    rm -rf -- "$scratch"
    if [[ -n $generation && ! -L $release ]]; then
        rm -rf -- "$generation"
    fi
}
trap cleanup EXIT

exec 9>"$root/install.lock"
flock 9
if [[ -f $release/source/install-stamp.json ]]; then
    exit 0
fi
if [[ -e $release || -L $release ]]; then
    printf 'Caminho inesperado na instalação do Hermes: %s\n' "$release" >&2
    exit 1
fi

# A virtual environment stores absolute paths, so keep the runtime in its original directory.
generation=$(mktemp -d "$root/runtime.XXXXXXXX")
for component in source python uv; do
    url=$1
    digest=$2
    shift 2
    archive="$scratch/$component.tar.gz"
    curl --disable --fail --silent --show-error --location \
        --proto '=https' --proto-redir '=https' --retry 2 \
        --connect-timeout 15 --max-time 300 --output "$archive" "$url"
    printf '%s  %s\n' "$digest" "$archive" | sha256sum --check --quiet
    mkdir "$generation/$component"
    tar --extract --gzip --file "$archive" --directory "$generation/$component" \
        --strip-components=1 --no-same-owner
    rm -- "$archive"
done
bundle=$1
bundle_digest=$2
bundle_source_hash=$3
if [[ -n $bundle ]]; then
    cp -- "$bundle" "$scratch/webapp.tar.gz"
    printf '%s  %s\n' "$bundle_digest" "$scratch/webapp.tar.gz" | sha256sum --check --quiet
fi

mkdir "$scratch/home"
source="$generation/source"
venv="$source/.venv"
# A lab with restricted outbound access may need an HTTPS proxy to reach PyPI.
proxy_env=()
for key in HTTPS_PROXY https_proxy NO_PROXY no_proxy; do
    if [[ -n ${!key:-} ]]; then proxy_env+=("$key=${!key}"); fi
done
env -i HOME="$scratch/home" PATH=/usr/bin:/bin "${proxy_env[@]}" \
    UV_CACHE_DIR="$scratch/cache" UV_PROJECT_ENVIRONMENT="$venv" \
    "$generation/uv/uv" --no-config sync --directory "$source" \
    --python "$generation/python/bin/python${python_version%.*}" --no-python-downloads \
    --frozen --no-default-groups --no-install-project --no-build "${extras[@]}"

env -i HOME="$scratch/home" PATH=/usr/bin:/bin "$venv/bin/python" -IB - "$source" <<'PYTHON'
from pathlib import Path
import sys
import sysconfig

import aiohttp, browser_harness, openai, quickjs
from ruamel.yaml import YAML

# Make the source available to Hermes subprocesses without building a local wheel.
site_packages = Path(sysconfig.get_path("purelib"))
(site_packages / "hermes-source.pth").write_text(sys.argv[1] + "\n", encoding="utf-8")
PYTHON

if [[ $edition == webapp ]]; then
    # The pinned source includes the browser build, its lockfile and the
    # checksum-pinned Node/pnpm recipes. Keep the build away from the live profile.
    env -i HOME="$scratch/home" HERMES_HOME="$scratch/home/profile" PATH=/usr/bin:/bin \
        "${proxy_env[@]}" "$venv/bin/python" -IB - "$source" "$scratch" "$bundle_source_hash" <<'PYTHON'
import json
from pathlib import Path, PurePosixPath
import sys
import tarfile

import fastapi, python_multipart, starlette, uvicorn
from hermes_cli.webapp import prepare_webapp_renderer, webapp_dist_dir

source, scratch = map(Path, sys.argv[1:3])
bundle = scratch / "webapp.tar.gz"
if bundle.is_file():
    dist = webapp_dist_dir(source)
    dist.mkdir()
    with tarfile.open(bundle, mode="r:gz") as archive:
        members = archive.getmembers()
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
                raise SystemExit("Unexpected entry in the Hermes Webapp archive")
        archive.extractall(dist, members=members, filter="data")
else:
    dist = prepare_webapp_renderer(source, explicit=True)
receipt = json.loads((dist / "hermes-build.json").read_text(encoding="utf-8"))
if (receipt.get("product") != "webapp" or receipt.get("inputs", {}).get("sourceHash") != sys.argv[3]
        or not (dist / "index.html").is_file() or not any(dist.glob("assets/*.js"))
        or (dist / ".hermes-stale").exists()):
    raise SystemExit("Hermes Webapp build did not produce the expected renderer")
PYTHON
    # Only the built static renderer is required on the running gateway.
    rm -rf -- "$source/.build"
fi

# The upstream launcher reads the release identity from this file when .git is absent.
cat >"$source/install-stamp.json" <<EOF
{
  "schemaVersion": 2,
  "commit": "$commit",
  "tag": "v$version",
  "baseVersion": "$version",
  "displayVersion": "$version",
  "distance": 0,
  "source": "build",
  "distribution": "ansible",
  "updateMechanism": "external"
}
EOF
ln -sT -- "$generation" "$release"
printf 'Hermes instalado.\n'
