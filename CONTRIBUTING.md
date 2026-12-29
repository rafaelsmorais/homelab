# Contributing

You can develop and test this project on Linux without a Proxmox account,
a private inventory or a running VM. Start in the repository root and inspect
`git status --short`. Preserve unrelated edits and ignored operator files.

## Find the right place to change

| Area | Implementation | Tests or reference |
| --- | --- | --- |
| Command entry points | [Makefile](Makefile), [Ansible configuration](ansible.cfg) | [Inventory tests](tests/test_inventory.py) |
| Inventory and host selection | [Example](inventory/example.yml), [validation](playbooks/validate.yml), [guest checks](playbooks/tasks/guest.yml) | [Validation and limits](tests/test_inventory.py) |
| Proxmox lifecycle | [Provisioning play](playbooks/provision.yml), [API module](roles/proxmox_vm/library/homelab_proxmox_vm.py) | [Module tests](tests/test_proxmox_vm.py), [loopback HTTPS tests](tests/test_api.py) |
| Debian and Cloud-Init | [Agent base role](roles/agent_base/) | [Cloud-Init tests](tests/test_cloud_init.py) |
| T3, CLIs and Hermes | [Agent tools](roles/agent_tools/), [Hermes](roles/hermes/) | [Release and service tests](tests/test_agent_tools.py), [Hermes tests](tests/test_hermes.py) |
| LVM-thin checks | [Capacity helper](scripts/capacidade.py) | [Capacity tests](tests/test_capacidade.py) |

## Run the local checks

Use Python 3.12–3.14 with `venv` and `pip`, Git, GNU Make and OpenSSH. Install the
`openssl` command to run the local HTTPS tests. Without it, those tests are
skipped. The default virtual environment is `.venv/`.

```sh
make setup
.venv/bin/python -m pip install -r requirements-dev.txt
make check
make lint
```

`make check` runs Python unit and integration tests, checks playbook syntax,
and validates the public example. Use `make test` for the tests and `make syntax`
for the playbook syntax check. `make lint` uses the virtual environment's Ansible
Lint in offline mode. Run a smaller set during development with the
test module's filename.

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_inventory.py' -v
```

For a real deployment, follow [installation](docs/installation.md) separately.
The Ansible check modes behind `make plan` and `make preview-agents` still
contact live systems.

## Make a focused change

- Keep the controller compatible with [the pinned Ansible Core](requirements.txt)
  and built-in modules. Keep API calls on the controller and guest changes in
  the `agents` play. The `services` group has no guest roles.
- Add a failing test for a bug, then fix it and rerun the relevant checks.
  Use synthetic hosts, credentials and data. For a new setting, update its
  defaults, validation, example and guide together.
- Preserve check mode, TLS and SSH host verification, ownership checks,
  profile data and repeatability. Surface a failed prerequisite before any
  mutation it can prevent. Keep failure output free of sensitive values.
- When changing [tool releases](docs/agent-tools.md#tested-releases-and-the-archive-cache)
  or the [Hermes runtime](docs/hermes.md#pinned-runtime-and-dependencies),
  verify upstream artifacts and update pinned versions, URLs, file layouts
  and checksums together. Test installation, verification and an unchanged
  second application on an authorized disposable VM.
- Write documentation in English. Use relative links, sentence case headings
  and language-tagged code fences. Identify the machine and account for each
  command. Explain the expected result and any irreversible effect before the
  relevant step. Keep [AGENTS.md](AGENTS.md) short and [CLAUDE.md](CLAUDE.md)
  as its import. Check links, anchors, examples and `make help` after a rename.

## Prepare a change for review

Review both unstaged and staged changes. Stage only the intended paths. Check
the public commit identity before committing. Install
[Gitleaks 8](https://github.com/gitleaks/gitleaks) on the controller's `PATH`
or under `.venv/bin/` for the audit. The privacy rules were tested with 8.30.1.

```sh
git diff --check
git diff --cached --check
git diff --cached --stat
make audit
```

The audit rejects tracked files covered by the project's ignore rules. It
also checks history for files under `local/` and private inventories, including
binary files such as pairing QR codes. Gitleaks scans staged changes and local
history, including refs and reflogs. The [project rules](.gitleaks.toml) extend
its credential checks to cover MagicDNS names, private addresses, user home
paths and email addresses.

Use `.example.invalid` hostnames and documentation addresses such as `192.0.2.1`
in examples. Store real addresses, sign-in links, QR codes and screenshots in
`local/` or outside Git. Review the patch and the commits to be merged for
personal names, author and committer details, logs and credentials. Automated
checks cannot identify every personal detail or inspect the contents of images.

In the review summary, describe the behavior change, tests run, skipped checks
and recovery implications. Distinguish local test results from evidence on an
actual node. Use the [pilot checklist](docs/implementation-plan.md#pilot-checklist)
for changes that affect provisioning or guest behavior.
