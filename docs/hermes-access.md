# Private Hermes Webapp and iOS access

Use the same HTTPS origin for a browser and the [official Hermes mobile app][mobile].
The example keeps the Tailscale identity on a trusted, always-on Linux ingress host
on the mini PC. Only that host needs SSH reachability to the agent. The controller
can go offline after setup. The `services` VM has no part in this configuration.

1. A client on the tailnet connects to HTTPS port 443 of a dedicated [tsnet][tsnet] node.
2. Tailscale's [tsnet-proxy][proxy] terminates TLS and forwards HTTP and WebSockets
   to an SSH client bound to `127.0.0.1:912` on the ingress host.
3. The SSH client forwards only to `127.0.0.1:9120` in the agent VM. The Hermes
   gateway serves the Webapp and requires Nous sign-in.

The ingress is operator-managed infrastructure. The playbook configures only
the agent's Hermes runtime. Keep the existing [external isolation](operations.md#isolation)
and SSH identity checks. Do not put a tailnet node key, an ingress private key or
a Proxmox credential in the agent. Do not expose a LAN listener, advertise routes,
enable Funnel or forward a router port.

## Prepare an isolated SSH forward

Use separate unprivileged system accounts with locked passwords and no login shell.
The examples assume Debian, systemd, OpenSSH, and an unused **privileged** local
port 912. Check that `net.ipv4.ip_unprivileged_port_start` is greater than 912.
The private tunnel must be the only service on this loopback port.

- On the ingress host create `hermes-relay` and `hermes-edge`, each with a matching
  group and a private state directory under `/var/lib` (mode 0700). Generate a
  dedicated Ed25519 key as `hermes-relay` at `/var/lib/hermes-relay/id_ed25519`.
  Leave the private key on the ingress host.
- On the agent create `hermes-inlet`. Install only the relay's public key into
  its `.ssh/authorized_keys`, with this prefix on the same line. Replace the
  example address with the ingress source address as seen by the guest.
  Make the home and `.ssh` root-owned, accessible only to root and the inlet
  group (0750), and the key file root-owned and group-readable (0640).

  ```text
  from="192.0.2.1",restrict,port-forwarding,permitopen="127.0.0.1:9120",command="/usr/bin/false"
  ```

- On the agent review and install [the account-specific sshd policy](examples/70-hermes-inlet.conf)
  under `/etc/ssh/sshd_config.d/`. Verify `sshd -t` and the effective
  `sshd -T -C user=hermes-inlet,host=localhost,addr=192.0.2.1` settings.
  Confirm the normal management account's effective configuration is unchanged
  before reloading SSH. Test a new management session while keeping the original open.
- On the ingress host install [the client config](examples/hermes-relay.ssh_config)
  as `/etc/hermes-access/ssh_config`, replacing the example guest address. Pin
  the guest's Ed25519 host key under the alias `hermes-inlet` in
  `/etc/hermes-access/known_hosts`. Get that key through the already verified
  management connection or console. Use root ownership and relay group read
  access on these two files. Install [hermes-relay.service](examples/hermes-relay.service)
  in `/etc/systemd/system/`.

## Enroll the HTTPS endpoint

Enable MagicDNS and [HTTPS certificates][https] on the intended tailnet. Certificate
transparency logs disclose the DNS name. Choose a neutral machine name. Limit access
to the intended users and devices with tailnet grants. Only expose the HTTPS service.

Build the official proxy on a trusted Linux controller for the ingress host's
architecture. The example uses Go 1.27 and the Go module checksum database.

```sh
CGO_ENABLED=0 go install -trimpath tailscale.com/cmd/tsnet-proxy@v1.106.8
```

Install the binary as root at `/opt/hermes-access/tsnet-proxy` (0755) and
[hermes-edge.service](examples/hermes-edge.service) under `/etc/systemd/system/`.
These units use separate identities. Only the SSH client has the capability to
bind the privileged loopback port. The HTTPS proxy uses a userspace tailnet
listener and keeps its own identity in `/var/lib/hermes-edge`.

For initial enrollment, run the proxy as `hermes-edge` at a private terminal
before starting its systemd unit. Set `umask 077` and
`export TS_NO_LOGS_NO_SUPPORT=true` in that private shell and use the arguments
from the unit. Follow its
one-time approval link, confirm the new node in the intended tailnet and then
stop the foreground instance. Keep the approval link and node state private.
Do not run both instances against the same state directory.

```sh
systemctl daemon-reload
systemctl enable --now hermes-relay.service hermes-edge.service
systemctl is-active hermes-relay.service hermes-edge.service
```

The example uses a reserved, non-routable hostname. In the agent's private
inventory only, replace it with the full HTTPS origin assigned by MagicDNS,
including any suffix Tailscale added to the device name. The playbooks reject
the example origin before connecting to the guest.

```yaml
hermes_enabled: true
hermes_webapp: true
hermes_webapp_public_url: https://agent.example.invalid
hermes_mobile_connector: true
```

Set `hermes_mobile_connector` to provision the official mobile plugin for
device pairing and encrypted notification previews. The role keeps automatic
plugin installation off. The explicit opt-in enables only the pinned
[Hermes Mobile connector][connector] through the Hermes CLI. The phone
controls notification permissions and any separate device grants.

## Register Nous and connect

Use [the Webapp installation instructions](hermes.md#enable-the-hermes-webapp)
and choose a [prebuilt bundle](hermes.md#transfer-a-prebuilt-webapp-bundle)
for a small guest. The listener can remain unavailable until sign-in is
registered. Run the following as the agent user with the real HTTPS origin
set in `origin`. Reuse an existing Nous login if present.

```sh
"$HOME/.local/bin/hermes" auth add nous --no-browser
"$HOME/.local/bin/hermes" webapp register --redirect-uri "${origin}/auth/callback"
systemctl --user restart hermes-webapp.service
"$HOME/.local/bin/hermes" webapp --status
```

The role owns the `webapp.public_url` setting in its managed policy. Registering
the explicit callback leaves the profile's listener settings alone. To avoid
retaining a new provider credential on the agent, perform both registration
commands with the same pinned Hermes version in an isolated temporary home on
the controller instead. Set both `HOME` and `HERMES_HOME` to private temporary
locations. Transfer only `$HERMES_HOME/webapp/sign-in-registration.json`
over verified SSH into the agent's
`~/.local/share/hermes-ansible/profile/webapp/` (file 0600, directory 0700).
Protect any existing registration and dispose of the temporary login after
a successful transfer. Restart the user service if already running.

Run `make verify` on the controller. On a tailnet client check the certificate,
the redirect to Nous and the authentication boundary. A request without a
session to `/api/sessions` should return 401. The public discovery route
`/api/auth/providers` should offer Nous. Do not log OAuth redirects or cookies.

- **Browser** — Connect Tailscale, open the full HTTPS origin and sign in with
  the account used to register this installation.
- **iOS** — Connect Tailscale and open [Hermes Agent by Nous Research][ios].
  Select **Connect to a Self-Hosted Server → Direct**, paste the same HTTPS
  origin without an extra port or path, select **Browser** and tap **Connect**.
  Sign in with the same account and choose the agents.

## Pair notifications on iOS

In the official app open **Settings → Notifications → Instances**. Select
the server, allow notifications when prompted, and tap **Set up notifications**.
The app should report a paired phone, an up-to-date plugin and a connected
server platform. Notification pairing is per profile. Device Access settings
are separate. No phone data permissions are needed for chat.

If setup fails, confirm that the selected profile lists
`hermes-mobile-app-connector` as enabled in `hermes plugins list --user`.
After a manual connector change, let any running work finish, then use
`systemctl --user restart hermes-webapp.service` as the agent user.
Run `make verify` and retry setup in the app. Keep the plugin's private
state and pairing material inside the profile. Revoke a device in the app
before decommissioning its server.

## Operate or pause access

The gateway follows the agent VM's lifecycle. The systemd units restore the
tunnel when the guest is available. They do not change the VM's start-on-boot
policy. If a device key expires, renew the ingress identity on its own host.
A changed DNS name requires a new origin, matching registration and reapplication.

The proxy can print one-time authorization links, so its unit discards console
output. To diagnose an outage, check both unit states and the relay's loopback
listener first. For TLS or enrollment errors, stop only the edge unit, run
the proxy in a private terminal as described above, then restore the unit.
Keep diagnostic output out of shared logs.

To pause access, stop and disable `hermes-edge.service` and `hermes-relay.service`
on the ingress host first. Then [disable the Webapp](hermes.md#disable-the-webapp).
This prevents the relay from reaching a different process that later binds
the guest port. Preserve profiles and registration for recovery. When retiring
the integration, separately review the remaining tailnet device, SSH access,
and Nous registration for revocation.

[mobile]: https://hermesagent.com/docs/user-guide/mobile
[connector]: https://github.com/NousResearch/hermes-official-plugins/tree/94a700a16def7531a5f92044072a291b80978129/hermes-mobile-app-connector
[tsnet]: https://tailscale.com/kb/1244/tsnet
[proxy]: https://github.com/tailscale/tailscale/blob/v1.106.8/cmd/tsnet-proxy/tsnet-proxy.go
[https]: https://tailscale.com/kb/1153/enabling-https
[ios]: https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627
