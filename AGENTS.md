# Working on this homelab

Use the Linux controller from the repository root. Read the guide for the requested
task and open other references only as needed.

| Task | Guide | First step |
| --- | --- | --- |
| Change code or docs | [Contributing](CONTRIBUTING.md) | Inspect `git status --short` and the relevant tests. |
| Install or update | [Installation](docs/installation.md) | Identify the private inventory and target group. |
| Diagnose or rebuild | [Operations](docs/operations.md) | Check the guest identity and what must survive. |
| Disable or remove | [Removal](docs/removal.md) | Distinguish stopping a service, retiring a VM and cleaning the controller. |

## Boundaries

- For repository work, run `make setup` to install dependencies if needed, then
  `make check` with its local fixtures. Keep documentation and examples in English.
- Use [the example inventory](inventory/example.yml) for tests. Keep real data
  under ignored `local/` or outside the checkout. Never print or commit tokens,
  keys, profiles, private inventories or unredacted API responses.
- Only operate on infrastructure within the user's authorized scope. Even
  `make plan` contacts the real API and `make preview-agents` opens SSH.
  Check the node, group and VMIDs before any writes.
- Keep TLS and SSH identity checks enabled. Only record
  `pve_isolation_confirmed: true` after external isolation has been verified for
  that VM. Keep the Proxmox token on the controller.
- Configure and verify only `agents` over SSH. The optional `services` group
  gets infrastructure and initial Cloud-Init access only. Keep service
  applications and data outside this repository.
- Treat deletion as a separate, explicitly authorized operation. Confirm the
  exact target, backup and recovery path before proceeding. No Make target
  destroys a VM.

Report what changed, which checks ran, whether any live system was touched and
what still needs verification. Keep private details out of the report.
