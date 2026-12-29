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

## Enable the Hermes Webapp

On the selected agent in the private inventory, opt in to the browser-hosted Hermes
workspace and persistent gateway.

```yaml
hermes_enabled: true
hermes_webapp: true
```

For remote browser or official iOS access, set `hermes_webapp_public_url` to the
private HTTPS origin in the private inventory only. Keep the real address,
sign-in links and pairing QR codes under the ignored `local/` directory or
outside the checkout. Use a lowercase DNS hostname and an optional port, with
no path, credentials, query, or fragment. Leave the setting empty for loopback-only
use. On the controller, set `inventory` to the private inventory path and
`agent` to the selected agent's inventory name.

```sh
.venv/bin/ansible-playbook -i "$inventory" playbooks/agents.yml --limit "$agent" --check
.venv/bin/ansible-playbook -i "$inventory" playbooks/agents.yml --limit "$agent"
.venv/bin/ansible-playbook -i "$inventory" playbooks/verify.yml --limit "$agent"
```

The `hermes-webapp.service` user unit starts at boot through the SSH account's
existing systemd linger. It uses the role's normal Hermes profile and serves the
modern Webapp on `127.0.0.1:9120`. The role supplies a separate Hermes policy
layer for the listener and optional Chromium. The profile retains its model
settings, sessions, memory, and credentials. An existing `/etc/hermes` policy
blocks this opt-in, and an independent running Hermes gateway must be stopped
through its own supervisor before starting the role-owned service.

See [Private Hermes Webapp and iOS access](hermes-access.md) for HTTPS ingress and
the official app's sign-in flow. Complete that setup before verifying a remote
installation. Use `hermes webapp --status` as the guest SSH account to inspect
the listener without minting a launch link.

### Enable the iOS notification connector

On the same agent, set `hermes_mobile_connector: true` alongside
`hermes_webapp: true` and the private HTTPS origin in
`hermes_webapp_public_url`. Preview, apply, and verify using the same inventory.
Hermes installs and enables the official `hermes-mobile-app-connector` 2.1.0 at
commit `94a700a16def7531a5f92044072a291b80978129` in the gateway's default
profile. The first activation needs outbound access to the official catalog
and GitHub. Installation or activation restarts the role-owned gateway once.
An existing connector with a different provenance or revision requires
operator review before the role can continue.

If activation stops before the gateway restarts, `make verify` reports a
pending activation as a failure. Let active work finish and rerun
`make preview-agents`, `make agents` and `make verify` on the controller.
The role clears `mobile-restart-pending` after the service starts.

Pair the iPhone and send a test notification from the app using the
[private access guide](hermes-access.md). Device permissions are controlled
in the app. The role verifies the installed pin and enabled configuration
without reading pairing data.

To stop managing the connector, set `hermes_mobile_connector: false` and
reapply. To also stop the connector, wait for the gateway to become idle.
As the guest SSH account, disable the plugin and restart the managed gateway.
Its installed files and pairing data remain available.

```sh
"$HOME/.local/bin/hermes" --profile default plugins disable hermes-mobile-app-connector
systemctl --user restart hermes-webapp.service
```

### Transfer a prebuilt Webapp bundle

By default the guest builds the renderer from the pinned commit. Hermes' builder
uses its checksum-pinned Node and pnpm tools and a frozen workspace lockfile.
It needs HTTPS access to the package registries and enough memory and disk space
for the frontend build. To avoid building on a small guest, build on a Linux
controller from the same checksum-verified Hermes source and use its
`hermes webapp --build-only` command in an isolated build environment. The
result is `apps/desktop/dist-webapp` within the source tree.

From the controller, set `source_tree` to the verified build checkout and
`bundle` to an absolute path outside Git. Archive the contents of the build
directory, including its receipt and hidden files.

```sh
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime='UTC 1970-01-01' \
  -C "$source_tree/apps/desktop/dist-webapp" -cf - . | gzip -n > "$bundle"
sha256sum "$bundle"
```

Set `hermes_webapp_bundle_file` to that controller path and
`hermes_webapp_bundle_sha256` to the reported SHA-256 in the same agent's
private inventory. The role checks the archive digest and source receipt before
publishing the runtime. The guest still installs the locked Python wheels
including the upstream `web` extra. Keep the bundle and inventory outside Git.

### Disable the Webapp

[Pause the private ingress](hermes-access.md#operate-or-pause-access) first.
Set `hermes_webapp: false` and `hermes_mobile_connector: false`, clear the three
Webapp URL and bundle settings, and reapply. The role stops its gateway and
removes the user service links.
Keeping `hermes_enabled: true` switches the launcher to the CLI-only release.
This can require a download if that release is absent. Profiles and installed
release generations remain available for re-enabling the feature.

## Disable Hermes or Chromium

To disable Hermes, disable the Webapp first if it was enabled. Set `hermes_enabled`
and `hermes_chromium` to `false` and reapply. The playbooks skip Hermes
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

With `hermes_webapp` enabled, verification also checks the managed policy, applied
revision, systemd unit, renderer receipt and Python Webapp dependencies. It waits
for the gateway to own the only listener on port 9120 at `127.0.0.1` and checks
its status through the gateway control socket. It needs no model credentials,
profile writes, external network requests, or browser login links. Testing a model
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
