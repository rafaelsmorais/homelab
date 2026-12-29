# Operate the homelab

## Isolation

Keep the private inventory, SSH key, and Proxmox API token on the Linux controller.
Supply `PVE_API_TOKEN` to the controller process from a vault for the API plan,
provisioning, and start steps. Use a limited lifetime and scope. Keep the token out of
shell history, repository files, logs, Cloud-Init, and the guest.

The agent account has passwordless sudo inside its VM. Treat everything in that VM as
accessible to every agent running there. Keep administrative credentials, service data,
workstation mounts, host sockets, SSH agent forwarding, and routing roles outside the
agent VM. Use a separate VM for projects that require separate credentials.

Before starting a VM, verify that controls outside the guest block access to management
networks, other VMs, workstations, and restricted internal destinations over IPv4 and
IPv6. Allow administrative SSH and the outbound access needed by the chosen repositories
and providers. Test the hypervisor console as a recovery path and review any VPN access.
Set `pve_isolation_confirmed` for each reviewed VM and confirm the network restrictions
from the guest after boot. See
[Proxmox prerequisites](proxmox.md#template-storage-and-network-prerequisites).

## Capacity

Run `make validate` on the controller to check the declared RAM budget for all VMs in
the inventory, including the optional `services` group.

```text
remaining_mib = capacity_total_mib - capacity_reserve_mib - capacity_other_mib - sum(vm_memory_mib)
```

Set the three `capacity_*` values in `all.vars`. Use the node's usable total RAM.
Include the host, virtualization overhead, and headroom in `capacity_reserve_mib`. Count
only guests outside the inventory in `capacity_other_mib`, including stopped guests.
Remove the optional group if you plan to allocate no memory to it. Validation rejects a
negative balance.

This budget covers configured RAM limits. Measure actual memory pressure, swap, CPU, and
I/O under representative peak load. The example's 2560 MiB was enough to test
installation in an isolated VM. Builds, multiple providers, and Chromium tabs can
exhaust that amount. Check `free -h` and `swapon --show` in the guest. Swap setup is
separate from this project.

### Optional LVM-thin capacity check

Run a reviewed copy of the [read-only capacity helper](../scripts/capacidade.py) as an
administrator on the Proxmox node. Replace the node and storage names and sum the RAM
and disk sizes of the guests you plan to add. The helper already counts existing guests.

```sh
python3 scripts/capacidade.py --node labnode --storage local-lvm \
  --memory-mib 2560 --disk-gib 48 --reserve-mib 2560 --margin-mib 512
```

The helper reads `pvesh get`, `lvs`, and `/proc/meminfo`. It takes the smaller of
available RAM minus the margin and total RAM minus the host reserve and all existing
guest RAM limits, including stopped guests. It then subtracts the requested RAM. It
projects pool data usage with the new disks fully written and checks current metadata
usage. Both use the 80% threshold by default. Set `--pool-percent` to change it.

| Exit code | Result |
| --- | --- |
| 0 | The proposed addition fits the screening limits. Check combined workloads, snapshots, and volume growth. |
| 1 | The RAM balance is negative or the pool threshold was reached. Review the proposed allocation. |
| 2 | Arguments, host conditions, or measurements were insufficient. Check the node, permissions, and LVM-thin configuration. |

The projection includes blocks already allocated and the full size of the new disks.
Assess potential growth of existing thin volumes and snapshots separately. Assess other
storage backends with their own measurements. Run this helper independently of Ansible
using your administrative access to the node.

## Connectivity

### First SSH connection

[Host key checking][host-key-checking] is enabled. Obtain the VM's Ed25519 host key
fingerprint through a trusted channel before the first SSH login. Check the Cloud-Init
boot output on the Proxmox console. If you already have a trusted console shell, run
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` in the guest. If you cannot verify
the fingerprint, stop before accepting it.

On the controller, replace the sample SSH user, address, port and key with the inventory
values. Compare the fingerprint at the prompt with the trusted one. Stop on any
mismatch.

```sh
ssh -o IdentitiesOnly=yes -o ForwardAgent=no -o StrictHostKeyChecking=ask \
  -o HostKeyAlgorithms=ssh-ed25519 -p 22 -i local/id_ed25519 agent@agents.example.invalid
```

In the guest, run `cloud-init status --wait` and check `hostname -s` and `id -un`
against the inventory. Confirm Python 3 is present and `sudo -kn id -u` returns `0`. See
[Cloud-Init status handling](proxmox.md#inventory-and-credentials) for warnings.

### Reach T3 over T3 Connect or SSH

After [installing T3](agent-tools.md), T3 Connect is allowed by default
(`agent_tools_t3_connect: true`). Ensure the external firewall allows outbound HTTPS
(`443`, for enrollment and relay setup) plus outbound TCP and UDP port `7844` from the
agent VM to the public internet (no inbound ports are needed).
On the agent VM as the managed SSH user, link the environment with `t3 connect link`,
run `systemctl --user restart t3code.service`, wait a few seconds, and check
`t3 connect status` (or run `t3 connect --for user@example.invalid` on the guest to
request enrollment, approve the matching code on a signed-in device, and rerun
`make agents` if the CLI rewrote `t3code.service`).

When upgrading an existing VM that previously disabled T3 Connect, applying the default
removes the role-managed blocking policy and can reactivate a previously authorized
guest after restart. Set `agent_tools_t3_connect: false` in the private inventory before
running `make agents` to retain the opt-out policy.

You can also connect T3 Desktop to the SSH destination, which is the only remote path
when `agent_tools_t3_connect: false`. For a local HTTP client, open a tunnel on the
controller using the same SSH parameters as above. Keep the listener on loopback,
leave T3 authentication enabled and treat pairing material as secret.

```sh
ssh -N -o ExitOnForwardFailure=yes -o ForwardAgent=no -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=yes -p 22 -i local/id_ed25519 \
  -L 127.0.0.1:3773:127.0.0.1:3773 agent@agents.example.invalid
```

Keep the tunnel open while using `http://127.0.0.1:3773` on the controller. Close it
with Ctrl+C when finished.

## Maintenance

After reviewing a configuration change, run `make preview-agents`, `make agents`, and
`make verify` on the controller. The preview requires working SSH, sudo, and Cloud-Init
and predicts changes without downloading packages. Repeat the same full configuration to
check for `changed=0` on a converged VM. See the [installation guide](installation.md)
for the initial setup.

Test updates on a disposable clone. Change tool versions and artifact checksums
together. After a test reboot, confirm T3 starts without an interactive login and repeat
`make verify`. In the guest, check the user service with
`systemctl --user status t3code.service` and its listener with `ss -ltn`. The expected
bind is `127.0.0.1:3773`.

System packages come from signed Debian repositories. Maintain Debian and Proxmox on a
separate update schedule. The tooling role retains older releases for processes that
still use them, so monitor disk usage. See the [agent tools](agent-tools.md) and
[optional Hermes and Chromium](hermes.md) guides for their maintenance details.

## Rebuild an agent VM

**If you suspect compromise, isolate the old VM before starting.** Block
its network access outside the guest and revoke exposed credentials from a
trusted workstation. Use fresh identities and a trusted backup. Exclude
executables and credentials from the suspect VM.

1. For a routine rebuild, back up projects, unpushed commits, uncommitted
   changes, untracked files, conversations and settings to protected storage
   outside the VM. Pause processes that write to these files or use a
   consistent export. Test restoring the backup in isolation. Backup and
   restore are manual steps.
2. Keep the previous VM available for recovery. Prepare a separate private inventory
   with a new VMID, hostname, SSH destination, and dedicated key. Budget for both VMs if
   they will coexist on the node. Use another environment for the rehearsal if capacity
   is tight.
3. With the API token on the controller, review the plan for the replacement. Use the
   same inventory override for the remaining provisioning, start, SSH configuration, and
   verification steps in the [installation guide](installation.md). Verify isolation
   before start and check the new SSH host key from the console.

   ```sh
   make INVENTORY=local/rebuild/hosts.yml plan
   ```

4. Restore only reviewed data and sign in to providers again. The agent role restores
   [GitHub SSH over port 443](agent-tools.md#github-ssh-on-port-443). Authorize the
   new VM's own client key separately if you use GitHub SSH. Start fresh agent
   sessions. If you use a VPN, give the replacement its own identity.
5. Run a disposable task and compare restored projects and local changes with
   the backup before retiring the old VM. Follow the [removal guide](removal.md)
   for the separate administrative cleanup.

The [documented rebuild rehearsal](implementation-plan.md#what-has-been-verified) used a
fresh repository checkout and restored a sample project while preserving the previous
VM. It checked the commit, an uncommitted change, and an untracked file after reapplying
Ansible. Validate your own recovery data before retiring a VM.

[host-key-checking]: https://docs.ansible.com/projects/ansible/latest/inventory_guide/connection_details.html
