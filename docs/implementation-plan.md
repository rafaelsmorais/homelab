# Implementation plan and acceptance criteria

The goal is to rebuild a Debian 13 agent VM from a clean checkout, a private
inventory and separately managed credentials. The optional services VM receives
only a full clone and initial access. Its applications and data belong to the
operator.

## Deliverables

| Phase | Acceptance criterion | Evidence |
| --- | --- | --- |
| 1. Inventory | Initialization preserves local edits. Validation rejects duplicate IDs, shared SSH endpoints, overlapping groups and insufficient RAM. | Local tests |
| 2. Proxmox | Planning performs reads only. A new full clone stays off until an explicit start. An unchanged second application makes no writes. | Loopback API and isolated Proxmox VE |
| 3. Agents | SSH installs the selected tools. Verification passes after reboot. An unchanged run reports `changed=0`. | Debian 13 on KVM and Proxmox VE |
| 4. Services | Only the explicit services targets provision or start this group. No guest play targets it. | Playbook tests and isolated Proxmox VE |
| 5. Pilot | Confirm permissions, isolation, storage and resource limits in the intended environment. | Required per deployment |
| 6. Recovery | Restore the required work to a different VM and compare it with an independent backup. | Sample project tested. Repeat with your own data. |

## Pilot checklist

Use the [installation guide](installation.md) for commands. Record results,
elapsed time and any manual interventions privately.

1. **Prepare a new target.** Check [template and API permissions](proxmox.md),
   console access, the external backup and [capacity](operations.md#capacity).
   Allocate a free VMID and unique name. Use another node if both VMs cannot
   safely coexist.
2. **Check the stopped clone.** Compare the plan with the intended hardware,
   disk, Cloud-Init and network. Provision, inspect the clone and repeat the
   plan. Resolve any unexplained changes before continuing.
3. **Verify isolation.** Check the external firewall and recovery path before
   confirming isolation for each VM. After start, verify the guest identity,
   SSH host key, sudo and intended network restrictions. Stop the pilot if
   access exceeds the intended boundary.
4. **Exercise the agents.** Preview, apply and verify. Sign in to the required
   providers inside the guest. Run a small task per provider on a throwaway
   project. Reapply, reboot in a maintenance window, and verify that the T3
   service returns without an interactive login or an always-on controller.
5. **Measure a representative workload.** Start with one coding task. Check
   available RAM, memory pressure, swap, CPU, I/O and disk growth during builds,
   browser use and combined load. Adjust concurrency or capacity before relying
   on the setup.
6. **Check services separately.** If needed, provision the optional group and
   verify its separate network and absence of guest configuration by this
   project.
7. **Rehearse recovery.** Follow [the rebuild procedure](operations.md#rebuild-an-agent-vm).
   Compare restored work and access before switching over. Keep the old VM and
   any existing network functions available until the replacement is accepted.

If a step fails, pause the transition. Inspect Proxmox task history and resolve
the cause before retrying. Keep the previous VM as a fallback. Test a previous
tool revision in isolation if needed. Reverting a commit cannot restore disk
contents. [Retirement](removal.md#retire-a-vm) is a separate decision.

For release updates and local checks, see [Contributing](../CONTRIBUTING.md).

## What has been verified

- **Controller.** Clean checkouts passed setup, inventory creation and local
  checks with Python 3.12, 3.13 and 3.14. A temporary HTTPS endpoint exercised
  both inventory groups, unknown certificates, failed responses and a second
  VM without an isolation confirmation. The latter caused zero writes.
- **Proxmox.** An isolated Proxmox VE 9.3.1 node under nested KVM used a
  privilege-separated token, the cluster CA and LVM-thin. Two full clones used
  separate bridges and disks expanded to 48 and 32 GiB. Provision and start
  were repeatable. An unrelated VMID, a duplicate name and a CPU change on a
  running guest were rejected. A read-only plan succeeded for a VMID missing
  write privileges. The clone request returned HTTP 403 and reported no change.
  The capacity helper counted both guest limits and measured pool usage.
- **Guest software.** Tests covered T3, all three provider CLIs and optional
  Hermes and Chromium. Reapplying after reboot without internet access made no
  changes. Verification detected a missing Codex helper. Applying the role with
  a trusted cache repaired it and preserved the test profiles.
- **Runtime limits.** A local simulated model let Hermes query T3 through its
  terminal. Chromium executed JavaScript headlessly. Hermes blocked
  [unattended browser execution](hermes.md#optional-chromium-and-tool-approval).
  Real provider sign-ins and workloads remain part of the pilot.
- **Recovery.** A fresh checkout provisioned another VM with a new name, VMID,
  address and SSH key while the original VM stayed powered off. A sample Git
  project was restored manually from an external backup and opened in T3.
  The commit, an uncommitted change and an untracked file matched after
  reapplying Ansible. Real credentials and conversation histories were outside
  this rehearsal.
