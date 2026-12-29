# Agent tools on Debian 13

Set these variables in the inventory for the `agents` group or an individual agent VM.
The example shows the role defaults. See [installation](installation.md) for the
controller setup.

```yaml
agent_tools_providers: [codex, opencode, antigravity]
agent_tools_github_cli: false
agent_tools_cache_dir: ""
agent_tools_t3_connect: true
hermes_enabled: false
hermes_chromium: false
```

`agent_tools_providers` selects which provider CLIs the role installs alongside T3 Code.
Use any subset of the three names with each name listed once. Set
`agent_tools_providers: []` to select no managed provider CLIs. Leave
`agent_tools_cache_dir` empty for guest downloads or set it to an absolute path on the
Ansible controller. `agent_tools_t3_connect` defaults to `true` (opt-out) so T3 Connect
remains available on the agent VM; set it to `false` to block T3 Connect with a machine
policy. The last two settings enable
[Hermes and its optional Chromium integration](hermes.md).

## Apply a selection

Run these commands on the controller from the repository root after the agent VM is
reachable over SSH. Use the same `INVENTORY` override for all three if you use a
separate inventory file.

```sh
make preview-agents
make agents
make verify
```

`make preview-agents` connects over SSH in Ansible check mode and reports pending
changes without installing packages, downloading tool archives, or restarting T3.
`make agents` applies the configuration to the `agents` group. `make verify` inspects
the installation over SSH and checks the running T3 service. Repeat it after reboot to
check service persistence.

Reapply `make agents` after removing a provider from the list. The role removes that
provider's link in `~/.local/bin` if it points into the managed release store.
Independent commands, old releases, provider profiles, and T3 data in `~/.t3` remain
available. A provider installed independently can still be available on the service's
`PATH`.

## Node.js for Antigravity

Selecting `antigravity` installs the pinned Node.js LTS runtime before the provider.
The Debian base packages include `libatomic1`, which the Linux x64 binary requires.
The role links `node` at `~/.local/bin/node` on the T3 service's `PATH`. An
independent installation at that path blocks the change. The role leaves system
packages and shell profiles for other Node.js installations alone.

After applying the selection, run `make verify` on the controller. It checks the
archive's installed executable and runs `node --version` with the T3 search path.
Retry Antigravity sign-in in T3. Installing or repairing Node.js alone does not
restart T3. Deselecting Antigravity stops Node.js management and keeps the
existing runtime and link available to projects.

## GitHub SSH on port 443

On each agent VM, `make agents` configures the managed account's SSH client for
GitHub, independently of GitHub CLI. Standard GitHub SSH clone URLs with the
remote user `git` use [ssh.github.com on TCP 443](https://docs.github.com/en/authentication/troubleshooting-ssh/using-ssh-over-the-https-port).
Allow outbound SSH on that port. HTTPS-only proxies can still block SSH.
No change is needed to inbound SSH, outbound port 22 or T3.

The role manages `/etc/ssh/ssh_config.d/10-homelab-github.conf` and
`/etc/ssh/homelab-github-host-key`. OpenSSH passes the server key and its
fingerprint to the helper during connection setup. The helper accepts only
[GitHub's published Ed25519 fingerprint](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints).
If GitHub rotates that key, verify the new fingerprint independently and update
the helper and its test before reapplying. Keep strict host checking enabled.

`make verify` checks both files and the effective SSH settings offline.
Earlier settings in the account's `~/.ssh/config` take precedence. If verification
fails, inspect the effective route on the VM as the managed user with
`ssh -G -l git github.com`. Expect `hostname ssh.github.com`, `port 443`
and `fingerprinthash SHA256`. Check for a conflicting `HostKeyAlias` that changes
the host key lookup from `[ssh.github.com]:443`.
The role leaves personal SSH files alone. After a rebuild, authorize a dedicated
client key for the new VM separately and test access to the intended repository.
Keep private keys out of the inventory and leave agent forwarding disabled.

## GitHub CLI

The [example inventory](../inventory/example.yml) enables `agent_tools_github_cli: true`
on `lab-agents`. For an existing private inventory, add that setting to the desired
agent host on the controller and [apply the selection](#apply-a-selection). The
default is `false`. GitHub CLI works with any provider selection, including `[]`.

The role links the pinned binary at `~/.local/bin/gh` on the T3 service's `PATH`.
An independent command at that path blocks installation. Check for system-wide
copies with `type -a gh` as the SSH user on the guest. The managed command takes
precedence for T3. Installing or repairing GitHub CLI alone leaves T3 running.

Run `~/.local/bin/gh --version` as the SSH user on the guest to check the version.
Ansible verifies the executable and link without signing in or reading GitHub
credentials. If needed, [sign in](https://cli.github.com/manual/gh_auth_login)
on the guest with `~/.local/bin/gh auth login`. Without a credential store,
GitHub CLI can save the token in plain text. Only grant access appropriate for
agents running under that account. Keep credentials out of the inventory.

Setting `agent_tools_github_cli: false` stops installation and verification. It
leaves the command, release and account data in place. See
[Adjust tool selection](removal.md#adjust-tool-selection) to retire the managed link.

## T3 Code service and verification

Use the [pinned Ansible Core release](../requirements.txt) and a Debian 13 amd64 guest
with AVX2. The playbooks connect as the non-root `ansible_user` with passwordless sudo.
The base role installs the [system dependencies](../roles/agent_base/defaults/main.yml)
and enables systemd lingering for that account.

The `agent_tools` role enables `t3code.service` in the user's `default.target` and adds
`~/.local/bin` to its `PATH`. T3 listens on `127.0.0.1:3773` with LAN access and
Tailscale Serve disabled.

By default (`agent_tools_t3_connect: true`), T3 Connect is allowed: the role does not
install `/etc/t3code/policy.json`, removes a previously role-managed Homelab blocking
policy if present, and fails before making changes if an unrelated external machine
policy exists at that path. Removing the prior blocking policy on an upgraded VM can
reactivate T3 Connect automatically on restart if the guest already holds stored T3
Connect authorization in `~/.t3`. To keep T3 Connect disabled on an existing inventory,
set `agent_tools_t3_connect: false` before running `make agents`.

To link the VM to your T3 account without modifying the Ansible-managed unit, sign in
over SSH as the managed user and run `t3 connect link` followed by
`systemctl --user restart t3code.service` (in addition to outbound HTTPS `443` for
enrollment and relay setup, allow outbound TCP and UDP port `7844` to the public
internet in the external firewall, and wait a few seconds for the tunnel to connect
before checking `t3 connect status`). To request enrollment without signing in
on the guest, run `t3 connect --for user@example.invalid` on the guest, approve the
matching code on a signed-in device, and rerun `make agents` on the controller if the
CLI rewrites `t3code.service`.

To opt out of T3 Connect, set `agent_tools_t3_connect: false`. The role then uses sudo
to publish `/etc/t3code/policy.json` with `limits.connect: false` (still refusing to
overwrite an unrelated external machine policy) and restarts T3 so remote access stays
restricted to SSH. Follow the
[SSH connection procedure](operations.md#connectivity). See the T3 guides to the
[background service](https://t3.codes/docs/background-service) and
[remote access](https://t3.codes/docs/remote-access).

### Check the installation

Verification checks the selected tools' command links and the hashes of the files listed
in the release manifest. It checks linger, the enabled and active user unit, the running
T3 version, the policy state (`agent_tools_t3_connect`), the loopback TCP listener, and
an HTTP 200 response. When `agent_tools_t3_connect` is `true`, verification confirms no
machine policy is loaded and allows an optional active `connectTunnel`. When it is
`false`, verification confirms `/etc/t3code/policy.json` is loaded and no
`connectTunnel` is active. The service check expects the systemd main PID, the
listener, and the runtime state file to identify the same process running the pinned
binary. Recheck that assumption when updating T3.

`make verify` uses the same tool selection as `make agents`. It checks the local
installation without opening provider profiles or requesting pairing credentials.
Provider sign-in and model calls require separate runtime testing. After installation,
follow the instructions for [Codex](https://t3.codes/docs/providers-codex),
[OpenCode](https://t3.codes/docs/providers-opencode) or
[Antigravity](https://t3.codes/docs/providers-antigravity) on the VM.

For standalone use with collected guest facts, import the `agent_tools` role with
`tasks_from: verify`. In Ansible check mode (`--check`), this entry point validates
prerequisites but skips the release and running service checks. Run `make verify`
for the full checks. The `make preview-agents` target uses separate read-only
probes to predict changes.

## Tested releases and the archive cache

With the default empty cache setting, the guest downloads pinned archives as needed. To
install or repair these tools without guest internet access, download the original
archives from the [release manifest](../roles/agent_tools/vars/main.yml) and save them
on the controller using the filenames below.

Include `t3.tar.gz`, `gh.tar.gz` when GitHub CLI is enabled, and one archive for
each selected provider. For Antigravity, include both `agy.tar.gz` and `node.tar.gz`. Set
`agent_tools_cache_dir` to the absolute path of that directory, such as
`/path/to/agent-tools-cache`, and apply with `make agents`. The cache covers these
archives. APT and a first-time Hermes installation have their own network requirements.

| Tool | Tested version | Cache filename | Upstream release or package |
| --- | --- | --- | --- |
| T3 Code | 0.1.18 | `t3.tar.gz` | [Linux x64 release](https://github.com/pingdotgg/t3code/releases/tag/v0.1.18) |
| GitHub CLI (`gh`) | 2.108.0 | `gh.tar.gz` | [Linux amd64 archive](https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_linux_amd64.tar.gz) · [Checksums](https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_checksums.txt) |
| Codex | 0.180.0 | `codex.tar.gz` | [Release](https://github.com/openai/codex/releases/tag/rust-v0.180.0) · [Linux x64 musl package](https://github.com/openai/codex/releases/download/rust-v0.180.0/codex-package-x86_64-unknown-linux-musl.tar.gz) |
| OpenCode | 2.6.7 | `opencode.tar.gz` | [Linux x64 npm package](https://registry.npmjs.org/@opencode/cli-linux-x64/2.6.7) |
| Node.js LTS | 26.15.1 | `node.tar.gz` | [Linux x64 archive](https://nodejs.org/dist/v26.15.1/node-v26.15.1-linux-x64.tar.gz) · [Checksums](https://nodejs.org/dist/v26.15.1/SHASUMS256.txt) |
| Antigravity (`agy`) | 1.6.4 | `agy.tar.gz` | [Linux x64 archive](https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.4-4620199824064512/linux-x64/cli_linux_x64.tar.gz) |

The role uses only the configured cache as its archive source when the path is set. It
checks each archive's SHA-256 on the guest before extracting it, then verifies the
selected files in a temporary directory before publishing the release under
`~/.local/share/agent-tools`. The `opencode` and `agy` launchers disable automatic
updates. When changing a pin, update the manifest's version, URL, file layout, and
hashes together.

The role preserves the full Codex package layout and verifies the main binary,
`codex-code-mode-host`, `codex-exec-server`, the bundled `rg`, `bwrap`, and
`codex-voice-host`.
