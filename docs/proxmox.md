# Proxmox VE provisioning

The `proxmox_vm` role creates full QEMU clones and configures their hardware and
Cloud-Init through the Proxmox HTTPS API. Use the
[pinned Ansible Core release](../requirements.txt) on a Linux controller. The module
uses the Python standard library and Ansible module support.

The provisioning play selects `agents` or `services` and runs with `connection: local`,
`gather_facts: false`, and `serial: 1`. Run it as an unprivileged controller user.

## Template, storage, and network prerequisites

### Template

Use a stopped Debian 13 QEMU template on `pve_node` with Cloud-Init NoCloud, a system
disk at `scsi0`, and one Cloud-Init drive. Set the boot order to `scsi0`, configure a
single NIC at `net0` without VLAN trunks, and disable `onboot` and `autostart`. Start
from a trusted cloud image prepared for first boot, without preexisting keys or
profiles.

The role rejects extra data disks or ISOs, `cipassword`, `cicustom`, custom QEMU
arguments, hook scripts, VirtioFS mappings, and host PCI, USB, parallel, or serial
devices. A serial console in `socket` mode is allowed.
[Proxmox Cloud-Init documentation][proxmox-cloud-init-documentation]

### Storage

Make `pve_storage` available on the same node with support for VM images, full clones,
and disk growth. The storage content API must report volume ownership by VMID and the
exact byte size of `scsi0`. The target backend must accept exact whole-GiB sizes. The
role compares the reported size against `vm_disk_gib` and expands the disk to an
absolute size. Partition and filesystem growth depend on the Debian image, Cloud-Init,
or maintenance inside the guest.
[Proxmox storage documentation][proxmox-storage-documentation]

### Network

Prepare the bridge, VLAN, DHCP or static addressing, DNS, and firewall rules before
provisioning. The role configures `net0`, preserves its model and MAC, and sets
`firewall=1`. The NIC flag is one prerequisite for enforcement. Enable and verify the
effective policies at the applicable levels outside the guest, including IPv6 if
enabled. When `agent_tools_t3_connect` is `true` (the default), allow outbound TCP and
UDP port `7844` to the public internet from the agent VM in addition to outbound HTTPS
(`443`) for enrollment, relay setup, and relay-client downloads, so the T3 Connect
tunnel can connect without opening any inbound ports; keep internal, hypervisor, and
peer-guest destinations blocked. Record the operator's review with
`pve_isolation_confirmed`. See [isolation checks](operations.md#isolation) and the
[Proxmox firewall documentation][proxmox-firewall-documentation].

### Clone identity

Reserve unique VMIDs and names. Run one provisioner at a time and avoid concurrent edits
to guests, the template, and ACLs. Keep clones out of HA and automatic start workflows.
Proxmox checks VMID availability at query time and protects creation by VMID.
Cluster-wide name checks provide no atomic reservation.
[Proxmox VMID API][proxmox-vmid-api],
[Proxmox clone implementation][proxmox-clone-implementation]

## Bootstrap a Debian template

Reuse an existing template if it meets the prerequisites above. To create the first
template, use an administrative shell on the Proxmox node with Bash, `curl`, `awk`,
`sha512sum`, and `qm`. Replace the example VMID, storage, and bridge with a free VMID,
image-capable storage, and an existing isolated bridge. The bootstrap uses the
[Proxmox Cloud-Init procedure][proxmox-cloud-init-procedure] and the
[official Debian 13 amd64 cloud image][official-debian-13-amd64-cloud-image].

```bash
(
  set -euo pipefail
  template=9000
  storage=local-lvm
  bridge=vmbr10
  base=https://cloud.debian.org/images/cloud/trixie/latest
  image=debian-13-genericcloud-amd64.qcow2
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  cd "$work"
  curl -fSsL "$base/SHA512SUMS" -o SHA512SUMS
  curl -fSsL "$base/$image" -o "$image"
  awk -v file="$image" '$2 == file {print}' SHA512SUMS | sha512sum --check --strict -
  qm create "$template" --name debian-13-template --memory 2048 --onboot 0 \
    --ostype l26 --scsihw virtio-scsi-pci --net0 "virtio,bridge=$bridge,firewall=1"
  qm set "$template" --scsi0 "$storage:0,import-from=$work/$image"
  qm set "$template" --ide2 "$storage:cloudinit" --boot order=scsi0 --serial0 socket --vga serial0
  qm template "$template"
)
```

The checksum must pass before `qm create` runs. In the Proxmox console, confirm that the
chosen VMID now points to a stopped QEMU template with the imported disk at `scsi0`,
Cloud-Init at `ide2`, the expected `net0`, and the serial console in socket mode. Leave
the template unbooted so the clone can complete first boot.

If a step after `qm create` fails, leave the incomplete VM stopped and inspect its
configuration and imported volumes before resuming. Avoid rerunning the whole block
against the same VMID until you have reviewed that state.

Debian updates the `latest` directory over time. For repeatable builds, retain the
verified image and checksum or select a versioned Debian image directory.

## Inventory and credentials

Use the [example inventory](../inventory/example.yml) with the
[installation guide](installation.md).

| Purpose | Inventory variables |
| --- | --- |
| Proxmox endpoint | `pve_url` is the HTTPS origin, such as `https://pve.example.invalid:8006`. `pve_node` is the node name, `pve_template_id` is the integer template VMID, and `pve_storage` is the target storage. |
| Controller files | `pve_pubkey_file` is an absolute path to a file containing one OpenSSH public key. `pve_ca_path` is an optional absolute path to an additional PEM CA bundle. |
| VM identity | `inventory_hostname` becomes the single DNS label for the VM. `ansible_user` becomes the non-root Cloud-Init user. `vm_id` is the reserved integer VMID. |
| Hardware | `vm_cores`, `vm_memory_mib`, and `vm_disk_gib` are YAML integers. The VM uses one CPU socket. `vm_cpu` defaults to `host`. |
| Network | `vm_bridge` selects the bridge. `vm_ipconfig` accepts `ip=dhcp` or `ip=IPv4/CIDR,gw=IPv4`. The role sets an explicit VLAN tag only when `vm_vlan` is an integer from 1 to 4094. |
| Start | `pve_isolation_confirmed` is a YAML boolean that must be set for each guest. Keep it `false` until you review isolation. The role defaults `pve_start` to `false`. A start requires both values to be `true`. |

Use a dedicated Proxmox identity with a privilege-separated API token. Store the secret
in a vault when you create it and pass the full value in `USER@REALM!ID=SECRET` format
to the Ansible process through `PVE_API_TOKEN`. The module adds the authentication
prefix.

The module verifies TLS directly against the configured endpoint. Use a name or IP
covered by the API certificate. To trust the cluster CA, retrieve
`/etc/pve/pve-root-ca.pem` through a verified administrative channel, save the public
certificate as `local/ca.crt`, and set `pve_ca_path` in the inventory.
[Proxmox API](https://pve.proxmox.com/wiki/Proxmox_VE_API),
[Proxmox API tokens and permissions][proxmox-api-tokens-and-permissions]

The role sends the public key to Cloud-Init with its comment removed and sets
`ciupgrade=0` to disable automatic package upgrades at first boot. Proxmox generates the
Cloud-Init `user` field from `ciuser`. Some Cloud-Init versions report exit code 2 for
the legacy string form of that field. The guest role accepts that specific deprecation
when Cloud-Init reports completion and it is the only warning. Investigate any other
warning or error from the guest console.
[Proxmox Cloud-Init implementation][proxmox-cloud-init-implementation],
[Cloud-Init exit codes][cloud-init-exit-codes]

## API permissions

Apply the ACLs to the dedicated user and the privilege-separated token. In Proxmox
administration, check the token's effective permissions on each path. Scope write access
to the listed template, reserved VMIDs, storage, and network resources used by the role.

| ACL scope | Privileges |
| --- | --- |
| `/vms` with propagation | `VM.Audit` to list all VMs and containers and read current and pending names across the cluster, including guests with their own ACLs. A failed read stops provisioning. This grant exposes other guest configurations to the provisioning identity. |
| `/vms/<template>` | `VM.Clone` for cloning and `VM.Config.Disk` so the storage content API exposes the source volume. |
| `/vms/<vm_id>` | `VM.Allocate`, `VM.Config.CPU`, `VM.Config.Memory`, `VM.Config.Network`, `VM.Config.Options`, `VM.Config.Cloudinit`, and `VM.Config.Disk`. Grant `VM.PowerMgmt` only to IDs the token may start. |
| `/storage/<storage>` | `Datastore.Audit` on the storages the role checks and `Datastore.AllocateSpace` on the storages needed for cloning and resizing. Include source storage used by the clone. |
| Applicable bridges, VNets, and VLANs | `SDN.Use` at the applicable Proxmox network paths, including the inherited template bridge when required. |

The tested setup used Proxmox VE 9.3.1, a user in the `pve` realm, a privilege-separated
token, and LVM-thin. Both identities received the listed ACLs. The template and target
roles also included `VM.Audit` explicitly. The untagged Linux bridges used
`/sdn/zones/localnetwork/vmbr10` and `/sdn/zones/localnetwork/vmbr20`. Use the paths for
your network.

`VM.Allocate` also authorizes destructive API operations on the granted IDs. The token
can follow its own tasks by UPID.
[Proxmox API viewer](https://pve.proxmox.com/pve-docs/api-viewer/),
[Proxmox storage permission checks][proxmox-storage-permission-checks],
[Proxmox task API implementation][proxmox-task-api-implementation]

## Expected results and recovery

1. **Plan.** Check capacity, VMID and name reservations, and network configuration
   before running the [installation workflow](installation.md). `make plan` runs Ansible
   with `--check`, reads the live API using the token, and predicts changes. Validate
   write permissions and real capacity separately. In the Proxmox VE 9.3.1 test, check
   mode succeeded for a VMID where the subsequent clone returned HTTP 403.
2. **Provision.** Before the first API batch, the controller validates the selected
   group, the existence of the public key and optional CA files, and isolation
   confirmations for a start. API writes run in sequence, so earlier VMs may be
   configured when a later VM fails. Provisioning creates a full clone and prepares it
   while stopped with automatic start disabled. Its description records clone identity
   and preparation state. Preserve that description.
3. **Start.** Power on the prepared clone after reviewing isolation. The API confirms
   when the VM is running. Check Cloud-Init and SSH separately after boot. The
   `services` workflow ends at the API. The SSH configuration and verification playbooks
   target only `agents`. Reapplying the same provisioning or start command to a matching
   VM should report no changes. An existing running VM stays running when `pve_start` is
   `false` and its configuration matches.
4. **Recover.** After a timeout or API error, check the Proxmox task history for clone,
   disk expansion, and start. Each successful task reports `exitstatus=OK`. Wait for
   locks to clear, fix the cause, and reapply. A complete clone with the expected
   management description can resume configuration. Inspect the Proxmox console if the
   VMID points to an unmarked VM, a temporary clone configuration, or a VM started
   before preparation finished. The role rejects these cases and leaves the guest in
   place.
5. **Reapply.** For a stopped, managed VM the role can change CPU and RAM, disable
   automatic start, or grow `scsi0`. Resolve pending Proxmox changes before reapplying.
   Changes to networking, the Cloud-Init user, or the public key after preparation need
   manual review of the inventory and guest. The role rejects hardware changes on a
   running VM, changes to storage location, and disk shrinkage.

## Test provisioning locally

Run the simulated provisioning tests on the controller from the repository root.

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_proxmox*.py'
```

These tests use synthetic data. Verify Debian boot, connectivity, storage behavior, and
effective ACLs for each deployment. See the
[implementation plan](implementation-plan.md) for the recorded tests and pilot checks.

[proxmox-cloud-init-documentation]: https://pve.proxmox.com/pve-docs/chapter-qm.html#qm_cloud_init
[proxmox-storage-documentation]: https://pve.proxmox.com/pve-docs/chapter-pvesm.html
[proxmox-firewall-documentation]: https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html
[proxmox-vmid-api]: https://pve.proxmox.com/pve-docs/api-viewer/#/cluster/nextid
[proxmox-clone-implementation]: https://github.com/proxmox/qemu-server/blob/master/src/PVE/API2/Qemu.pm
[proxmox-cloud-init-procedure]: https://github.com/proxmox/pve-docs/blob/master/qm-cloud-init.adoc
[official-debian-13-amd64-cloud-image]: https://cloud.debian.org/images/cloud/trixie/latest/
[proxmox-api-tokens-and-permissions]: https://pve.proxmox.com/pve-docs/chapter-pveum.html#pveum_tokens
[proxmox-cloud-init-implementation]: https://github.com/proxmox/qemu-server/blob/master/src/PVE/QemuServer/Cloudinit.pm
[cloud-init-exit-codes]: https://docs.cloud-init.io/en/latest/explanation/return_codes.html
[proxmox-storage-permission-checks]: https://github.com/proxmox/pve-storage/blob/master/src/PVE/Storage.pm
[proxmox-task-api-implementation]: https://github.com/proxmox/pve-manager/blob/master/PVE/API2/Tasks.pm
