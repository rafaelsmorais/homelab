# Install the homelab

Run the Make commands from the repository root on a Linux controller. This
procedure creates a Debian 13 VM on an existing Proxmox VE node. Start with a
free VMID and keep any existing workload available until the new VM passes
verification.

## 1. Prepare the controller

Use Python 3.12–3.14 with `venv` and `pip`, GNU Make, an OpenSSH client and
Bash. The `openssl` command enables the loopback HTTPS tests. The initial setup
needs access to the Python packages in [requirements.txt](../requirements.txt).
If `python3` points to another version, select a supported interpreter with
`make PYTHON=python3.12 setup` in place of the first command below.

```sh
make setup
make check
make init
```

Expect the tests and syntax checks to pass. `make init` creates
`local/hosts.yml` with private file permissions when it is missing. The
[example](../inventory/example.yml) uses reserved domains. Keep your actual
settings in the ignored `local/` directory.

For a second environment, use `make INVENTORY=local/pilot/hosts.yml init`.
Pass the same `INVENTORY=local/pilot/hosts.yml` to every subsequent Make command
that uses an inventory. Paths based on `inventory_dir` resolve beside that file.

## 2. Set up access and inventory

Prepare the [template, network, storage and API permissions](proxmox.md)
before using the live API. The controller needs HTTPS access to the node and
SSH access to the agent VM. The guest needs access to Debian repositories.
For T3 and provider archives, allow guest downloads or use the controller's
[archive cache](agent-tools.md#tested-releases-and-the-archive-cache).
The optional [Hermes installer](hermes.md#pinned-runtime-and-dependencies)
needs separate download access.

Use a dedicated SSH key pair. For the default inventory, create one only if
both key paths are free.

```sh
ssh-keygen -t ed25519 -f local/id_ed25519 -C homelab
```

Keep the private key on the controller. If it has a passphrase, load it into
your local SSH agent with `ssh-add local/id_ed25519`. The API receives only
the public key. SSH agent forwarding stays off.

For `local/pilot/hosts.yml`, use `local/pilot/id_ed25519` in both commands.
The example resolves both key paths relative to the inventory directory.

Edit the selected inventory (`local/hosts.yml` by default).
Keep `pve_isolation_confirmed: false` on every new VM.

| Section | Set or check |
| --- | --- |
| `all.vars` | HTTPS origin, node, template VMID, storage, public key and optional CA file. Use one node, template and storage per inventory. |
| Memory | Enter the node's usable RAM, host reserve and limits of other guests, including stopped ones. See [capacity](operations.md#capacity). |
| `agents.hosts` | Choose a unique short hostname, VMID and SSH endpoint. Set the Cloud-Init user, CPU, RAM, disk and bridge. The guest needs x86-64 with AVX2. |
| Networking | Choose DHCP or static IPv4. With DHCP, reserve the address or update `ansible_host` after boot. Specify `ansible_port` if the external SSH port differs from 22. |
| Tools | The example enables [GitHub CLI](agent-tools.md#github-cli) for `lab-agents` and selects Codex, OpenCode and Antigravity with [Node.js LTS](agent-tools.md#nodejs-for-antigravity). T3 Connect defaults to enabled. For T3 alone, set `agent_tools_providers: []` and `agent_tools_github_cli: false`. [Hermes, Chromium, and Webapp](hermes.md) are opt-in. |
| `services` | Remove this optional group if you only want agents. Otherwise its guests count toward the memory budget even before provisioning. |

Choose an `ansible_user` whose name is free for both a user and a group in
the Debian image. Debian 13 already has an `operator` group, which can prevent
Cloud-Init from creating the login. If an older private inventory still uses
`operator`, change it to an unused name such as `svcadmin` before provisioning.
`make init` preserves existing inventories.

```sh
make validate
```

This checks the inventory locally. A nonnegative balance covers the declared
RAM limits. Confirm actual capacity, storage and free VMIDs on the node.
Every Make target for a group acts on **all members of that group**. Use a
separate inventory to isolate a pilot from existing deployments.

## 3. Plan and provision a stopped clone

All API targets use `PVE_API_TOKEN` on the controller. Inject the full
`USER@REALM!ID=SECRET` value into the Make process from your secret manager.
For interactive Bash, use this block for one API command at a time. Replace
only the `make plan` line with the target for the current step. The token read
in the subshell goes out of scope when that command finishes.

```bash
(
  set +x
  set -e
  IFS= read -r -s -p 'Proxmox API token > ' PVE_API_TOKEN
  printf '\n'
  export PVE_API_TOKEN
  make plan
)
```

1. Run `make plan`. Review every VMID and proposed action in the `agents`
   group. This reads the real API in [check mode][check-mode].
   A plan cannot reserve capacity or prove write access.
2. After reviewing the plan, run `make provision`. Check the stopped clone's
   hardware, disk, Cloud-Init drive, network and management description in
   Proxmox. An existing running VM stays running.
3. Run `make plan` again. Expect `changed=0` for the provisioned hosts.
   For a partial failure, follow [Proxmox recovery](proxmox.md#expected-results-and-recovery)
   before retrying.

## 4. Verify isolation and start

Check [network isolation](operations.md#isolation) outside each guest. Confirm
that the guest cannot reach the management network and that the operator can
still use the emergency console. Record the operator's confirmation with
`pve_isolation_confirmed: true` **only for the VMs that passed**. Start requires
confirmation for the entire selected group.

Run `make start` using the token procedure above. This command reapplies the
desired configuration and can create a missing clone before powering it on.
Wait for Debian and Cloud-Init to finish. A running QEMU process alone does
not establish SSH readiness.

## 5. Configure and verify agents

Follow the [first SSH connection procedure](operations.md#connectivity).
Verify the host fingerprint through a trusted channel before accepting it.
Confirm that the guest hostname and account match the inventory and
`sudo -kn id -u` returns `0`. Confirm the intended network restrictions.

Use a dedicated guest. The `make agents` step installs packages and tools
and configures T3. If reusing a guest, back up existing copies of the files
below first. Here `~` refers to the managed SSH user's home.

| Guest file | What `make agents` changes |
| --- | --- |
| `/etc/ssh/ssh_config.d/10-homelab-github.conf` | Routes the managed account's Git connections to [GitHub over SSH on port 443](agent-tools.md#github-ssh-on-port-443). |
| `/etc/ssh/homelab-github-host-key` | Installs the helper that checks GitHub's Ed25519 host fingerprint. |
| `~/.local/bin/node` | Links the pinned [Node.js runtime](agent-tools.md#nodejs-for-antigravity) when Antigravity is selected. An independent command at this path blocks installation. |
| `/etc/t3code/policy.json` | Absent by default (`agent_tools_t3_connect: true`), removing a prior role-managed blocking policy. When `agent_tools_t3_connect: false`, writes the role-managed blocking policy. Both modes fail before mutating if an unrelated external policy exists. |
| `~/.config/systemd/user/t3code.service` | Installs the user unit, enables it and starts T3. |
| `~/.t3/service.env` | Updates the `agent_tools` block for local access and sets file permissions to `0600`. |

Back on the controller, run each command separately. Review the preview
before applying. These steps use SSH and do not need the Proxmox token.

```sh
make preview-agents
make agents
make verify
```

Expect `failed=0` and `unreachable=0`. Repeat `make agents` with the same
inventory and expect `changed=0`. Connect to the [T3 service](agent-tools.md)
through T3 Connect or over SSH and authenticate the selected providers inside
the guest. Test one disposable project before moving any work.

## 6. Optionally provision services

Use the same token procedure with `make plan-services`, then
`make provision-services`. Inspect the stopped clone and repeat the plan.
Verify the separate network and record isolation for this VM before
`make start-services`. The playbooks never use SSH on this group. Manage
any applications separately.

## Next steps

Run the [pilot and recovery checks](implementation-plan.md) for your node.
Use [operations](operations.md) for ongoing maintenance and
[removal](removal.md) to retire the setup.

[check-mode]: https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html
