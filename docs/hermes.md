# Hermes Agent on Debian 13

Set `hermes_enabled` for the `agents` group or an individual agent VM to add Hermes. Set
`hermes_chromium` to add the optional headless browser. Both settings default to
`false`, and enabling Chromium requires enabling Hermes. This example enables Hermes
with Chromium.

```yaml
hermes_enabled: true
hermes_chromium: true
```

From the repository root on the controller, follow the
[installation guide](installation.md) to preview, apply and verify with the same
inventory.

```sh
make preview-agents
make agents
make verify
```

The preview connects to the agent VM and reports pending changes without downloading or
installing Hermes or Chromium. Applying installs the
[Hermes Agent 1.1.2 CLI][hermes-agent-1-1-2-cli] for the SSH account at
`~/.local/bin/hermes`. Use it on demand.

The launcher adds `~/.local/bin` to the `PATH` of its child processes so the terminal
tool can find T3 on the same account. Set up model access before running the agent.

## Disable Hermes or Chromium

To disable Hermes, set both options to `false` and reapply. The playbooks skip Hermes
installation and verification. The existing launcher, runtime, profile, Chromium
packages, and browser configuration remain on disk. An existing launcher still works
with the settings from its last application.

To keep Hermes and disable the role's Chromium integration, set `hermes_chromium: false`
with `hermes_enabled: true` and reapply. The role rewrites the launcher without its
automatic Chromium configuration and skips Chromium-specific verification. The installed
packages and the role's browser configuration file remain on disk. An independent
browser policy can still select Chromium.

## Use Hermes on demand

The role launcher defaults `HERMES_HOME` to `~/.local/share/hermes-ansible/profile`. Set
`HERMES_HOME` explicitly when you want to use a different profile. The first run can
create data in the selected profile. The role manages its own files and rejects an
independent command at `~/.local/bin/hermes` to preserve that installation.

After configuring a model provider for the selected profile, choose a disposable
T3 project on the VM. The query can send thread metadata to the configured
provider. Use only data you are allowed to share.

Replace the path with the guest project's directory. Keep the single quotes
around the prompt so the terminal that Hermes opens can expand `$PWD`.

```sh
cd /path/to/project &&
  "$HOME/.local/bin/hermes" chat --oneshot \
    -q 'Use the terminal to run t3 thread list --project "$PWD" --json and summarize the result.'
```

`--oneshot` exits the client after the query. If the profile has no active gateway or
gateway service, the [Hermes CLI][hermes-cli] starts a local
[sessions gateway][sessions-gateway] that exits when idle.

## Optional Chromium and tool approval

With both switches enabled, the role installs
[Debian Chromium](https://packages.debian.org/trixie/chromium) and `chromium-sandbox`
from APT without recommended packages. On launch, it selects `/usr/bin/chromium` in
headless mode through a private configuration layer. The launcher applies this layer
only if `HERMES_MANAGED_DIR` is empty or unset and `/etc/hermes` is absent as a
directory. With an administrator-managed layer, set these
[browser options][browser-options] in that policy to select the same browser.

```yaml
browser:
  executable_path: /usr/bin/chromium
  headed: false
```

The launcher disables Hermes' automatic installation of optional components. Enable the
`browser` and `terminal` toolsets for a session to make `browser_exec` available. Hermes
treats `browser_exec` as local Python execution and applies its approval safeguards. In
testing with Hermes 1.1.2, Chromium ran JavaScript headlessly and Hermes denied
`browser_exec` in an unattended session. Use an interactive session to review and
approve the request when appropriate.

## What verification checks

`make verify` checks Hermes only when `hermes_enabled` is true. It compares the command
link and launcher against the expected configuration, checks the pinned revision's
installation stamp and Python version, and imports representative dependencies from the
virtual environment. With `hermes_chromium` enabled, it also checks that
`/usr/bin/chromium` is executable and that the private browser configuration matches the
role's template.

These checks inspect the installation without starting the Hermes CLI or Chromium. They
need no model credentials, profile writes, or external network requests. Testing a model
query, browser launch, or `browser_exec` approval requires a separate session.

Contributors can import the `hermes` role with `tasks_from: verify` and the same
settings to run the inspection by itself. That entry point also runs its checks in
Ansible check mode. The `make preview-agents` target previews configuration only.

## Pinned runtime and dependencies

The role requires Ansible Core 2.20 or later, facts for the Debian 13 amd64 guest, and a
non-root `ansible_user` with no global `become`. The guest needs system Python 3,
`bash`, `ca-certificates`, `curl`, `coreutils`, `tar`, `gzip`, and `util-linux` for
`flock`. Among the Hermes tasks, only Chromium package installation uses passwordless
sudo. Git and the T3 user service support project queries like the one above.

The role pins Hermes commit `d8778557d325ba4ad5c7da02ec9717c7e7b72e66`, CPython 3.14.9,
and uv 0.13.5. The installer checks SHA-256 for each archive before extraction. It uses
uv to install the base wheels from the pinned revision's `uv.lock` without building
packages or resolving new versions. The virtual environment imports the pinned source
directly. Extras, terminal UI engines, and upstream installer tools may require
additional dependencies. Update the
[role pins and checksums](../roles/hermes/vars/main.yml) together. Check the
[upstream runtime pins][upstream-runtime-pins] and
[uv lock and sync documentation][uv-lock-and-sync-documentation] when upgrading.

The first install needs HTTPS access from the guest to GitHub, PyPI, and their artifact
hosts. For a restricted network, configure an HTTPS proxy for the guest and configure
APT separately for Chromium. Reapplying a published revision skips the Hermes downloads.
Publishing a new runtime keeps older generations available for running processes.
Reproducing the same bytes later depends on retaining matching archives and wheels, and
on using an APT snapshot for the Debian packages.

[hermes-agent-1-1-2-cli]: https://github.com/NousResearch/hermes-agent/releases/tag/v1.1.2
[hermes-cli]: https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/user-guide/cli.mdx
[sessions-gateway]: https://github.com/NousResearch/hermes-agent/blob/v1.1.2/gateway/run_sessions_only.py
[browser-options]: https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/user-guide/features/browser.md
[upstream-runtime-pins]: https://github.com/NousResearch/hermes-agent/blob/v1.1.2/pm/lock.json
[uv-lock-and-sync-documentation]: https://docs.astral.sh/uv/concepts/projects/sync/
