# Disable or remove the homelab

Choose the smallest change that meets the operator's goal. There is no
automatic uninstall or destroy target. Deleting a checkout leaves the VMs
running. Removing an inventory entry leaves the corresponding VM in Proxmox.

| Goal | Procedure |
| --- | --- |
| Change the provider list or stop managing Hermes | [Adjust tool selection](#adjust-tool-selection) |
| Pause browser and iOS access to Hermes | [Pause private access](hermes-access.md#operate-or-pause-access) |
| Stop T3 and keep the VM | [Pause T3](#pause-t3) |
| Keep Debian and uninstall the managed tools | [Remove tools in place](#remove-tools-in-place) |
| Replace a VM while keeping a fallback | [Rebuild an agent VM](operations.md#rebuild-an-agent-vm) |
| Delete a specific clone and its disks | [Retire a VM](#retire-a-vm) |
| Remove local dependencies or access | [Clean up the controller](#clean-up-the-controller) |

Before interrupting active work, identify the environment and account, check for
running sessions, and arrange a safe stopping point. Protect projects, local
changes, untracked files, conversations and profiles in an **external backup**.
Test a restore before deleting data.

## Adjust tool selection

Edit the private inventory on the controller. Review all affected hosts in
`agents` before applying a group-wide change.

- Remove individual names from `agent_tools_providers` or set it to `[]` to
  remove all managed provider links from the user's command directory while
  keeping T3. Installed releases, profiles and independent commands remain.
- Set `agent_tools_github_cli: false` to stop managing GitHub CLI. To take it off
  the managed path, inspect `~/.local/bin/gh` as the SSH user on the guest and
  unlink only the shortcut to the managed `gh` release. This preserves
  `~/.config/gh` and any stored authentication. Revoke access separately.
- To opt out of T3 Connect, set `agent_tools_t3_connect: false` and apply below.
  The role publishes `/etc/t3code/policy.json` with `limits.connect: false` and
  restarts T3 so remote access uses SSH only. To also clear stored T3 Connect
  authorization from the guest profile, run `t3 connect logout` as the SSH user.
- To remove Chromium selection from the launcher, set `hermes_chromium: false`
  while keeping `hermes_enabled: true` and apply once. The packages stay installed.
- To stop managing the iOS connector, set `hermes_mobile_connector: false`.
  This retains the plugin and phone pairings. To stop the plugin itself,
  use `hermes plugins disable hermes-mobile-app-connector` in the agent
  profile and restart the managed gateway when idle. Disconnect a paired
  phone in the app before retiring the installation.
- To stop the Webapp, deselect the mobile connector if configured, then
  [pause the ingress](hermes-access.md#operate-or-pause-access)
  first. Set `hermes_webapp: false` and clear `hermes_webapp_public_url`,
  `hermes_webapp_bundle_file` and `hermes_webapp_bundle_sha256`.
- To stop managing Hermes entirely, also set `hermes_enabled` and
  `hermes_chromium` to `false`. The role stops its Webapp and removes its
  user service links. The launcher and runtime remain on disk. See the
  [Hermes lifecycle](hermes.md#disable-hermes-or-chromium).

```sh
make validate
make preview-agents
make agents
make verify
```

`make verify` checks the selected tools. Inspect any removed command separately
with `command -v` on the guest. A disabled provider may still have an active
account or session. Revoke access separately if required.

## Pause T3

On the **agent VM**, sign in as the managed SSH user. Finish or save active
work. To stop the service now and prevent it from starting at the next login
or boot, run the following [systemd commands][systemd-commands].

```sh
systemctl --user disable --now t3code.service
systemctl --user show t3code.service --property=UnitFileState --property=ActiveState
ss -ltn 'sport = :3773'
```

Expect `UnitFileState=disabled`, `ActiveState=inactive` and no listener on
port 3773. This preserves the guest, software and profiles. To resume, run
`systemctl --user enable --now t3code.service`
on the guest and `make verify` on the controller. Running `make agents` also
enables and starts T3 again.

## Remove tools in place

Use this path only for an agent VM that must keep its OS. Exclude it from
future configuration runs first. If it is the last agent, retire the active
inventory as described [below](#retire-a-vm). Pause T3 and close Hermes and
provider sessions. Revoke any credentials being retired while you still have
access to their issuers.

1. As the SSH user, inspect `~/.local/bin/{t3,gh,node,codex,opencode,agy,hermes}`
   with `readlink`. Unlink only shortcuts pointing into the managed directories
   below. Preserve independent commands and any links of uncertain origin.
2. Confirm the unit's path with
   `systemctl --user show t3code.service --property=FragmentPath --value`.
   Remove the role-owned `~/.config/systemd/user/t3code.service` and run
   `systemctl --user daemon-reload`. Remove only the `agent_tools` managed
   block from `~/.t3/service.env`. Preserve other settings.
3. Once no processes use them, remove the managed releases and their links
   under `~/.local/share/agent-tools/`. Preserve `~/.t3/` and provider data
   unless their deletion is separately authorized.
4. If Hermes was installed, inspect `~/.local/share/hermes-ansible/`.
   **Keep the default `profile/` directory and any custom `HERMES_HOME`.**
   If Webapp was enabled, [pause its ingress](hermes-access.md#operate-or-pause-access)
   and disable the user service before excluding the VM. Verify that
   `systemctl --user is-active hermes-webapp.service` reports no active service.
   Account for the role's `hermes-webapp.service`, `webapp-policy/`,
   `webapp-applied`, any `mobile-restart-pending` marker from an interrupted
   activation and any leftover `webapp-*.tar.gz` transfers.
   The ingress units, relay key and tailnet registration have a separate
   lifecycle on the ingress host.
   Confirm that no installer or Hermes process is running. Identify each
   release symlink's `runtime.*` target inside this directory before removing
   the link and its target. Remove the managed `hermes` launcher and
   `install.lock`. If Chromium was enabled, also remove the role's
   `browser/config.yaml` and remove `browser/` only if empty.
5. Have the guest administrator check whether projects still need
   [GitHub SSH on port 443](agent-tools.md#github-ssh-on-port-443). If retiring
   this configuration, remove the role-owned `/etc/ssh/ssh_config.d/10-homelab-github.conf`
   first, then `/etc/ssh/homelab-github-host-key` once no other configuration
   references it. Preserve personal SSH files.
6. Have the guest administrator review `/etc/t3code/policy.json`, systemd
   lingering and packages such as Chromium. Restore prior settings only with
   evidence of their previous values. Leave shared policies, system packages
   and other users' services intact.

Check that the unit and managed links are gone and port 3773 remains closed.
Verify the retained files against the backup. The normal verification play
expects T3 to be installed and running.

## Retire a VM

**Deleting a VM destroys its configuration and owned disks.** An agent needs
explicit authorization for that exact operation and target. A request to
rebuild or pause a VM alone does not authorize deletion. If the scope or
ownership is unclear, stop at the inspection step.

1. **Identify the clone.** On the intended Proxmox cluster, match the node,
   VMID, name, storage and disks against the private inventory. Check the
   description for `homelab/ansible/proxmox_vm:v1` and the matching node,
   template, VMID, name and `state=ready`. For the optional CLI steps, set
   `VMID` to this verified numeric ID in an administrative shell on that node.
   Investigate incomplete clones, locks, pending tasks or mismatches.
   Never select the source template.
2. **Check dependencies.** Confirm an independent recovery copy and review
   backup jobs, replication, networking and other consumers. Treat the
   `services` VM as a separate target with its own data owner, even if the
   repository installed no applications there. Leave it untouched when
   retiring an agent VM.
3. **Prevent recreation.** Suspend any outside provisioning jobs. Preserve
   a protected copy of the inventory, then remove the retiring entry from
   active inventories. Run `make validate` on each remaining inventory.
   Validation requires at least one agent. For the last agent, archive the
   inventory outside active paths and retain a private record of surviving
   VMs. A later provision or start can recreate a listed VM.
4. **Shut down gracefully.** Use **Shutdown** in Proxmox or run
   [`qm shutdown "$VMID"`][qm-shutdown] on the node. Wait for success and confirm
   `qm status "$VMID"` reports `stopped`. If shutdown hangs, investigate
   from the console. At this point you can still restart the VM if you
   need to roll back.
5. **Delete only the approved VM.** Recheck identity and the disk list, then
   use **Remove** on that VM in Proxmox or run [`qm destroy "$VMID"`][qm-destroy]
   on the node. Leave these options off unless separately authorized.
   `--purge` also removes references from jobs and HA configuration.
   `--destroy-unreferenced-disks` also deletes other disks matching the
   VMID across enabled storage.
6. **Verify the result.** Check the completed task and confirm the VM is
   absent. Verify that the source template, other guests, shared storage,
   networks and independent backups remain available. Review leftover job
   references before reusing the VMID.

Before deletion, a rollback can use the preserved inventory and stopped guest
after rechecking its isolation. After deletion, recover data from a verified
backup and follow the [rebuild procedure](operations.md#rebuild-an-agent-vm).

## Clean up the controller

- If retiring the environment, revoke its dedicated
  [Proxmox API token][proxmox-api-token]
  and review its ACLs. End any shell holding `PVE_API_TOKEN` or run
  `unset PVE_API_TOKEN`. Clearing a shell variable leaves the token valid on
  the server until it expires or is revoked.
- Check all remaining guests and inventories before retiring a key. Remove only
  the dedicated key from the local SSH agent and the corresponding authorized
  keys on surviving machines when appropriate. Preserve shared host keys,
  CA certificates and the operator's other SSH identities.
- To remove only the controller dependencies, delete the dedicated `.venv/`
  in this checkout, or the specific `VENV` created for this installation.
  Recreate it with `make setup`. Review ignored files with
  `git status --short --ignored` before removing a checkout. Preserve the
  private inventory, keys, backups and any uncommitted work you still need.

[systemd-commands]: https://www.freedesktop.org/software/systemd/man/latest/systemctl.html
[qm-shutdown]: https://pve.proxmox.com/pve-docs/qm.1.html#cli_qm_shutdown
[qm-destroy]: https://pve.proxmox.com/pve-docs/qm.1.html#cli_qm_destroy
[proxmox-api-token]: https://pve.proxmox.com/pve-docs/pveum.1.html#cli_pveum_user_token_delete
