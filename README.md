# Proxmox homelab with Ansible

Build a disposable Debian 13 VM for coding agents on an existing Proxmox VE
node. A Linux controller creates the VM through the HTTPS API and configures it
over SSH. Once installed, the VM runs independently of the controller.

| Inventory group | What Ansible manages |
| --- | --- |
| `agents` | A full clone, Cloud-Init, Debian dependencies and headless T3 Code. The example adds GitHub CLI (`gh`), Codex, OpenCode and Antigravity. Hermes, its Webapp, and Chromium are optional. |
| `services` | An optional full clone with CPU, memory, disk, networking and initial Cloud-Init access. No SSH play or application deployment runs here. |

T3 listens on `127.0.0.1:3773` inside the agent VM. T3 Connect is allowed by
default (opt-out via `agent_tools_t3_connect: false`), and SSH remains available
in both modes. Keep an external backup of projects, conversations and profiles
you need to recover. Rebuilding the guest restores the managed software. Your
data needs its own restore procedure.

## Try it without a Proxmox server

From a fresh checkout on Linux, use Python 3.12–3.14 with `venv` and `pip`, GNU
Make and OpenSSH. Install the `openssl` command for the local HTTPS tests.

```sh
make setup
make check
make init
```

`make setup` installs the pinned Ansible Core release in `.venv/`. The checks
use synthetic data and a loopback server. `make init` copies the
[example inventory](inventory/example.yml) to `local/hosts.yml` once and
preserves an existing file. No credentials or live hosts are needed.

Expect the test suite to report `OK` and the Ansible recap to show
`failed=0` and `unreachable=0`. Task names and some runtime messages are
in Portuguese.

**[Install the homelab](docs/installation.md)** when you have an existing node,
a Debian 13 Cloud-Init template and a network isolated from management systems.
The agent VM needs an x86-64 CPU with AVX2. Start with `make help` for the
available targets.

## Guides

| Goal | Guide |
| --- | --- |
| Prepare the template, storage, network and API permissions | [Proxmox prerequisites](docs/proxmox.md) |
| Plan, provision, start and verify an environment | [Installation](docs/installation.md) |
| Choose provider CLIs or use a local cache | [T3 and agent tools](docs/agent-tools.md) |
| Enable Hermes, Webapp, or headless Chromium | [Hermes](docs/hermes.md) |
| Check capacity, troubleshoot or rebuild a guest | [Operations](docs/operations.md) |
| Stop tools, retire a VM or clean the workstation | [Removal](docs/removal.md) |
| Review the tested scope and run a pilot | [Implementation plan](docs/implementation-plan.md) |
| Make and test changes | [Contributing](CONTRIBUTING.md) · [Agent instructions](AGENTS.md) |
