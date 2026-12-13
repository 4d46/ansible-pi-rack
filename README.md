# ansible-pi-rack

Ansible playbook to bootstrap and configure a Raspberry Pi homelab cluster. Designed for Raspberry Pi OS Lite (Debian 12 64-bit), it handles system hardening, K3s prerequisites (cgroups), and a standalone Docker installation.

## Features
- **Secure by Design**: Secrets and network details are never committed. They are injected at runtime via 1Password CLI (`op`).
- **OS Hardening**: Disables password authentication, root login, and configures passwordless sudo for the `admin` user. Onboard Bluetooth and Wi-Fi are disabled at boot (see [Onboard Radios](#onboard-radios-bluetooth--wi-fi)).
- **OS Updates**: Every deploy runs `apt dist-upgrade`, then `autoremove`. The autoremove clears old kernels and other leftover dependencies, which otherwise pile up with each kernel update. `make check` can't preview either step, because check mode doesn't refresh the package lists. A package upgrade can restart Docker (and so every container on that Pi) or leave a reboot pending (`/var/run/reboot-required`). To see what autoremove would take on a Pi: `sudo apt-get --dry-run autoremove`. Any package a role relies on is installed by name, so autoremove never takes it.
- **k3s Cluster**: A hardened k3s server on hosts in `k3s_servers`. Every download is pinned by sha256, system images come from a checksummed bundle, and secrets are encrypted at rest. Includes audit logging, Pod Security Admission, WireGuard between nodes and etcd snapshots (see [k3s Cluster](#k3s-cluster)). The `cpuset` and `memory` cgroups are enabled on every Pi.
- **Accurate Time**: chrony syncs to a LAN stratum-1 timeserver, cross-checked against NPL and the Debian pool (see [Time Synchronisation](#time-synchronisation)).
- **Docker Engine**: Installs Docker CE with log rotation configured to prevent SD card wear, on every Pi except k3s nodes (see [k3s Cluster](#k3s-cluster)).
- **CI Integrated**: GitHub Actions workflow for automated linting.

## Prerequisites
- [Ansible](https://docs.ansible.com/ansible/latest/installation_guide/intro_installation.html)
- [1Password CLI (`op`)](https://developer.1password.com/docs/cli/get-started/)
- [Make](https://www.gnu.org/software/make/)

## Setup

### 1. 1Password Vault Setup
Create an item in 1Password named **`System Credentials/PiRack`** with the following fields:

| Field | Description |
| :--- | :--- |
| `password` | The password for the `admin` user |
| `ssh-public-key` | Your public SSH key |
| `es pdc agent token` | Grafana PDC agent token |
| `es pdc cluster` | Grafana PDC cluster URL |
| `es pdc hosted grafana id` | Hosted Grafana ID for PDC |
| `tailscale authkey` | Tailscale authentication key |
| `rack subnet` | Network subnet for Tailscale routing (e.g., 192.168.1.0/24) |
| `gandi-livedns-token` | Gandi LiveDNS API token, for certbot DNS-01 challenges |
| `hostname-fqdn` | Fully-qualified domain name for the Let's Encrypt TLS certificate |
| `letsencrypt-email` | Contact email for Let's Encrypt certificate expiry/registration notices |
| `k3s-token` | k3s cluster token (password field: generate it in 1Password, 64 letters and digits). Joins nodes and is needed to restore an etcd snapshot, so this is its only lasting copy |
| `inventory` | (Text field) The contents of your `inventory.yml` |

`make kubeconfig` also creates a separate **document** item, `pi-rack kubeconfig`, in the same vault (see [k3s Cluster](#k3s-cluster)).

### 2. Local Configuration
1. Copy the example inventory:
   ```bash
   cp inventory.yml.example inventory.yml
   ```
2. Edit `inventory.yml` with your Pi's hostname and IP address.

## Usage

### Setup and Maintenance
Run `make` (or `make help`) to list every target with a one-line description, grouped by purpose, plus the options they accept (`ARGS`, `PR`, `SKIP_DEPS_CHECK`). Plain `make` only prints the list; it never deploys.

- `make deps`: Install the Python dependencies (hash-checked) and Ansible collections.
- `make deps-check`: Confirm the installed Python, packages and collections match the lock. Runs automatically before `make check` and `make deploy`, which stop on a mismatch (see [Local tooling check](#local-tooling-check)).
- `make lock`: Regenerate `requirements.txt` from `requirements.in` (see [Pinned dependencies](#pinned-dependencies)).
- `make lint`: Run `ansible-lint` on the playbook.
- `make clean`: Remove generated `vault.yml` and cache files.
- `make test`: Run the tests for the helper scripts in `scripts/` (also run in CI).

### Pinned dependencies
Everything this repo runs is pinned to an exact version, so an install today and an install in a year produce the same environment, and every change arrives as a reviewable PR:

| What | Where | How it's pinned | Updated by |
| :--- | :--- | :--- | :--- |
| Python | `.tool-versions` | exact version, used locally (asdf) and in CI | by hand |
| Python packages | `requirements.in` → `requirements.txt` | exact versions **and SHA-256 hashes**, indirect dependencies included | Dependabot |
| Ansible collections | `requirements.yml` | exact versions (Galaxy has no hash pinning) | Renovate |
| Container images | `group_vars/pis/vars.yml` | `tag@sha256:digest` | Renovate |
| GitHub Actions | `.github/workflows/` | commit SHA | Dependabot |

`requirements.txt` is generated by [pip-tools](https://pip-tools.readthedocs.io/) (`pip-compile --generate-hashes`); edit `requirements.in` and run `make lock`. Installing with `pip install --require-hashes` (as `make deps` and CI do) makes pip reject any downloaded file whose hash doesn't match the lock, so a tampered or re-uploaded package can't be installed silently. The hashes cover every file PyPI publishes for each version, so the same lock installs on macOS and Linux, but it is resolved for the Python in `.tool-versions`: after changing that, run `make lock` and `make deps`.

#### Local tooling check
Merging a dependency PR changes the lock, not what's installed on your machine. Ansible runs locally and ships module code to the Pis, so until `make deps` is run, `make check` and `make deploy` would use versions CI never tested. `scripts/check-deps` runs first and stops them if any of these differ:

- the running Python vs `.tool-versions`
- the interpreter `ansible` uses vs this one (so the packages checked are the ones it loads)
- each package in `requirements.txt` vs what's installed
- each collection in `requirements.yml` vs the copy Ansible will actually use (the first on its search path; the `ansible` package bundles older copies that win if yours is missing)

```
ERROR: local tooling doesn't match the lock:
  ansible-core: installed 2.20.9, locked 2.21.5

Run 'make deps' to install the locked versions.
```

The fix is `make deps`. To proceed anyway, for example when deliberately trying a newer version, set `SKIP_DEPS_CHECK=1` (`SKIP_DEPS_CHECK=1 make deploy`); it prints a warning so the run isn't mistaken for a normal one. The check needs no network access and takes under a second.

### Dependency Updates
- `make upgrades`: List the open Renovate and Dependabot PRs without opening GitHub: PR number, package, version change, update type (major/minor/patch), CI status, mergeability and age.
  ```
  #13  elasticsearch  8.19.22 → 9.5.4  major  checks ✓  mergeable  renovate  opened 2026-10-04
  ```
  This is `scripts/upgrades list`; run `scripts/upgrades help` for all commands. It needs the GitHub CLI (`gh auth login`) and `jq`, and is read-only.
- `make upgrade-review PR=13`: an AI risk review of one upgrade before you merge it. It prints a risk level, the breaking changes **that affect this rack** (and which don't, and why), what to do before and after deploying, whether rollback is possible, and what it couldn't determine. Each claim is labelled with its source: release notes, live facts, repo, or the model's general knowledge (verify those).

  It combines three inputs:
  1. **The PR**: the version change and the release notes Renovate includes. These are **untrusted** third-party text.
  2. **How the image is deployed here**: its pin in `group_vars` and the files of the role that deploys it.
  3. **Live facts** collected read-only from the Pis by `scripts/collectors/*.sh` (run via Ansible's `script` module): container config (env var *names* only, never values), plus image-specific facts such as Elasticsearch's upgrade-deprecation report and which client versions write to it, or which Home Assistant integrations are in use. Inventory hostnames, FQDNs built on them, IPv4 addresses and `*.ts.net` names are replaced with `<host>`/`<ip>` placeholders before anything is sent.

  `make upgrade-review PR=13 ARGS=--dry-run` prints exactly what would be sent and stops; `ARGS=--no-facts` skips the Pis.

  **How it calls Claude:** through your signed-in Claude Code CLI (`claude -p`), with no API key involved. It runs from an empty temporary directory in `--safe-mode` (no CLAUDE.md, hooks, skills, plugins or MCP servers) with **every tool disabled** (`--tools ""`). The model can only read the payload and answer in the JSON shape defined in `scripts/review/schema.json`. It can't run commands, read files or reach the network, whatever the release notes say. Text in the PR that tries to close its section and pose as facts is defused first. The output only goes to your terminal. The system prompt is in `scripts/review/system-prompt.md`. The model defaults to `claude-opus-5-5` at `high` effort (override with `UPGRADES_REVIEW_MODEL` / `UPGRADES_REVIEW_EFFORT`), and a review takes about a minute.

### Inventory Management (1Password Sync)
- `make inventory-pull`: Fetch the `inventory.yml` stored in 1Password.
- `make inventory-push`: Push your local `inventory.yml` to 1Password.
- `make inventory-diff`: Compare local inventory with the version in 1Password.

### Deployment
- **Initial Bootstrap**: Run once on fresh Pis using password authentication (needs `sshpass` on the control machine, e.g. `brew install sshpass`). Check the Pi's host key first (see [Host keys](#host-keys)):
  ```bash
  make deploy-bootstrap ARGS="--limit <newpi>"
  ```
- **Standard Deploy**: Run for all subsequent updates (uses SSH keys):
  ```bash
  make deploy
  ```
- **Dry Run**: Preview changes without applying them:
  ```bash
  make check
  ```

#### Host keys
Every run sends secrets to the Pis (the admin password hash, service credentials), so Ansible checks each Pi's SSH host key against `~/.ssh/known_hosts` before connecting. `ansible.cfg` uses `StrictHostKeyChecking=accept-new`, which is *trust on first use*:

- **A host not yet in `known_hosts`** is added automatically on first contact.
- **A host whose key has changed** stops the run with `REMOTE HOST IDENTIFICATION HAS CHANGED`. That is either a reimaged Pi or a different machine answering at its address, and only you can tell which.

Trust on first use is only as good as that first contact, so check a new Pi's key before its first run. On the Pi's console (keyboard and screen, not over the network):
```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```
and compare it with what the network sees, from the control machine:
```bash
ssh-keyscan -t ed25519 <pi-address> | ssh-keygen -lf -
```

**After reimaging a Pi** it has new host keys, so the run fails until the old entry is removed. Check the new key as above, then:
```bash
ssh-keygen -R <pi-address>
```
Use the address in `ansible_host`, since that is what Ansible connects to and what `known_hosts` records. If the key changed and you did *not* reimage the Pi, stop and find out why before removing anything.

### Container Versions
Every container image is pinned to an explicit tag in `group_vars/pis/vars.yml` (`*_image_tag`) — never `:latest`. Compose only pulls an image when it is missing, so `:latest` silently freezes at whatever was first pulled.

Each pin is `tag@sha256:digest`. The tag is for people to read; the digest is the image's content hash, and Docker refuses anything that doesn't match it. A tag that is re-pointed upstream (a compromised publisher account, or a legitimate rebuild) therefore can't change what gets deployed without a PR. Use the multi-arch index digest that the registry serves for the tag, so it resolves on the Pis' arm64. When adding a new image, include its digest. Renovate only updates digests that are already present.

[Renovate](https://docs.renovatebot.com/) watches those pins via the `# renovate:` comment above each one. It opens a PR that updates the tag and digest together when a newer image is published, and a digest-only PR if an existing tag is re-pushed. Its **Dependency Dashboard** issue lists every image and any pending updates. To upgrade:

1. Review and merge the Renovate PR (check the linked release notes for breaking changes).
2. `make deploy` — changing the tag makes Compose pull the new image and recreate the container.
3. `make versions` — confirm each Pi is running the pinned image.

Dependabot still handles GitHub Actions, Ansible collections and pip; Renovate only handles container images (`enabledManagers` in `renovate.json`).

#### Home Assistant pre-upgrade backups
When `make deploy` finds that the running Home Assistant image differs from `ha_image_tag`, it first pulls the new image, then stops HA and archives `config/` to `services/homeassistant/pre-upgrade-backups/pre-upgrade-<old-tag>-<timestamp>.tar.gz`, and only then starts the new version. Unlike HA's own backups, the archive includes the history database (`home-assistant_v2.db`) and the Zigbee database (`zigbee.db`), and it is consistent because HA is stopped while it is taken. HA's `backups/` and `.cache/` are left out. The newest 5 archives are kept (`homeassistant_backup_keep`). They are owned by root with mode `0600` because they contain `secrets.yaml` and HA's auth store. If the backup fails, HA is restarted on the old image and the play stops without upgrading.

To roll back an upgrade that broke something:

1. Revert the Renovate PR on GitHub, then `git pull`.
2. On the Pi, stop HA and restore the archive taken before the upgrade:
   ```bash
   cd ~/services/homeassistant
   sudo docker compose stop homeassistant
   sudo mv config config.broken
   sudo mkdir config
   sudo tar --extract --gzip --file pre-upgrade-backups/pre-upgrade-<old-tag>-<timestamp>.tar.gz --directory config
   sudo mv config.broken/backups config/   # keep HA's own backups
   ```
3. `make deploy` — this starts HA on the old image. The stopped container still names the newer image, so the deploy also takes one more archive, of the config you just restored. That's harmless.
4. Once HA is working, delete `config.broken`.

To test the failure path (backup fails → HA restarts on its current image and the play stops), pretend an upgrade is due and point the archive at a directory that doesn't exist:

```bash
make deploy ARGS="--limit homeassistant_nodes -e ha_image_tag=<newer-tag> -e homeassistant_backup_file=/nonexistent/test.tar.gz"
```

Both `-e` overrides exist only for that run, and nothing in git changes. `ha_image_tag` triggers the backup, and `-e` takes priority over the block's own `homeassistant_backup_file`, so `tar` fails just after HA is stopped. Expect the play to fail with "Pre-upgrade backup failed…", then check that `make versions` shows HA on its **old** tag with a fresh "Up" time. Use a tag you will upgrade to anyway, because the image is pulled before the backup step and stays on disk. HA is down for about 10–20 seconds.

### Glow Display (Smart Meter Readings)
A Hildebrand Glow display reads the smart meters and publishes live readings over MQTT. The `mosquitto` role runs a broker for it on the Home Assistant host, and the `homeassistant` role adds the sensors from `roles/homeassistant/templates/glow.yaml.j2`.

```
Glow display ──MQTT over TLS :8883──▶ Mosquitto ◀──127.0.0.1:1883── Home Assistant
```

**How it is locked down:**
- No anonymous access. Each user can reach only its own topics (`acl.j2`). `glow` can only *publish* to `glow/#`, so a leaked display password can fake readings but can't read anything. `homeassistant` can read `glow/#`.
- The display connects over TLS on port 8883, so the `glow` password and the readings are encrypted on the LAN. Its TLS offers a single cipher suite, `ECDHE-RSA-AES128-GCM-SHA256` (TLS 1.2), which needs an RSA certificate, so the `tls` role issues a second Let's Encrypt certificate for the same name with an RSA key (`<hostname>-rsa`, set by `tls_rsa_certificate`). HA keeps the ECDSA one. Both renew with `certbot renew`. Plain MQTT on 1883 is bound to loopback, for Home Assistant only.
- An nftables table (`pirack_mqtt`) drops ports 1883 and 8883 from everywhere except loopback, and admits only `glow_device_ip` to 8883. That includes the tailnet via the subnet router. It is loaded by `pirack-mqtt-firewall.service`, before Docker starts. Debian's own `nftables.service` stays disabled: its default config flushes the whole ruleset, which would wipe Docker's rules.
- The broker runs as a non-root user with a read-only filesystem and no capabilities.
- The broker can't read `/etc/letsencrypt`, where the key is root-only, so it gets its own copy (owned by its user, `0600`). Each deploy refreshes the copy, and a certbot deploy hook (`mosquitto-restart`) does it after each renewal of the RSA certificate and restarts the broker; the display reconnects within seconds. Without the hook the broker would keep the old certificate until it expired.
- The display must use the name on the certificate, and your local DNS must resolve that name to the host's LAN address. If DNS fails, readings stop until it is back.

**Setup:**
1. The host must be in `tls_nodes`, so it has certificates. Reserve an IP for the display on the router. Add `glow_device_ip` and `glow_device_id` to the Home Assistant host in `inventory.yml` (see `inventory.yml.example`), then `make inventory-push`.
2. Add `mqtt-glow-password` and `mqtt-homeassistant-password` to the PiRack item in 1Password, and run `make deploy`.
3. On the display (firmware 1.8.12 or later): **Settings → Metering → MQTT**. Enter `mqtts://` and the certificate's hostname, port 8883, user `glow` with its password, and topic prefix `glow`.
4. In Home Assistant: **Settings → Devices & services → Add integration → MQTT**. Broker `127.0.0.1`, port 1883, user `homeassistant`. The sensors appear under a *Glow display* device.
5. **Settings → Dashboards → Energy:** use *Electricity import* and *Gas import* (kWh) as the consumption sensors, *Electricity power* as the power sensor, and the *Octopus … unit rate* sensors as the prices (see [Octopus Prices](#octopus-prices-energy-dashboard-costs)).

**Checking it:**
```bash
# On the Home Assistant host: watch readings arrive. (-P puts the password in
# the process list while it runs; fine for a quick check on a single-user host.)
docker exec mosquitto mosquitto_sub -h 127.0.0.1 -u homeassistant -P '<password>' -t 'glow/#' -v
# Connect as the display does (from the host itself; the firewall drops other
# machines). Expect the cipher named and 'Verify return code: 0 (ok)'.
openssl s_client -connect <hostname>:8883 -servername <hostname> -verify_return_error \
  -tls1_2 -cipher ECDHE-RSA-AES128-GCM-SHA256 </dev/null
# Packets dropped by the firewall (rises if anything else tries 1883 or 8883).
sudo nft list table inet pirack_mqtt
```

Sensor values that would mislead the Energy dashboard become *unknown*: a total of 0 (the display sometimes sends one, and it would look like a meter reset) and a power reading of -8388.608 (the display's error value). Two checks guard every change to the HA files Ansible manages (`homeassistant_config_files`: the Glow and Octopus packages, and the Octopus macro). Before the restart, HA's own `check_config` catches YAML and schema errors, which would start HA in recovery mode. If it fails, that run's changes are undone (each changed file goes back to its previous version, a new one is removed, and the include block is removed if that run added it) and the deploy stops, leaving HA running. `check_config` doesn't validate MQTT sensors, though: HA skips an invalid one and logs an error. So after the restart, the deploy reads the container's log from the moment of the restart onwards, and fails on errors from the MQTT, REST or template integrations, template rendering, or HA's config loader.

### Octopus Prices (Energy Dashboard Costs)
The `homeassistant` role adds the current Octopus Energy prices as sensors, from Octopus's public API (`roles/homeassistant/templates/octopus.yaml.j2`). Prices need no account or API key. The Energy dashboard uses them to cost usage, so variable tariffs such as Agile (half-hourly prices) are costed at the price in force at the time. The smart meter's own rate, as the Glow display reports it, doesn't follow those tariffs.

```
Octopus API ──hourly──▶ schedule ──▶ schedule cache ──every minute──▶ price now
                       (REST)      (keeps the last good copy)    (octopus_price macro)
```

- **Sensors:** *Octopus electricity unit rate* and *Octopus gas unit rate* (GBP/kWh), and the two standing charges (GBP per day). Prices come from Octopus in pence including VAT; the sensors are in pounds.
- **Choosing the rate:** the `octopus_price` macro (`octopus.jinja.j2`, deployed to `custom_templates/`) picks the published rate covering now for your payment method. Variable tariffs list a direct-debit and a non-direct-debit rate; Agile and fixed tariffs list one, which applies to both. A rate ends exactly at its `valid_to`, so half-hourly prices change on time.
- **Outages:** a failed fetch makes the REST sensor unavailable and drops its rates, so a trigger-based template sensor keeps the last good copy. It survives restarts, so pricing continues through an API outage for as long as the published rates last (about a day for Agile, indefinitely for a rate with no end date). Once no rate covers now, the price sensor is *unavailable* rather than wrong, and the Energy dashboard stops costing until a fetch succeeds.
- **History:** the schedules and caches are excluded from the recorder, so the database doesn't store their rate lists every time they change.

**Setup:** add three fields to the PiRack item in 1Password, then `make deploy`. They are personal (a tariff code ends in your region letter), so they live in 1Password, not the repo or `inventory.yml`.

| Field | Example | Where to find it |
|---|---|---|
| `octopus-electricity-tariff-code` | `E-1R-<product>-<region>` | Your Octopus account, or via the account API |
| `octopus-gas-tariff-code` | `G-1R-<product>-<region>` | As above |
| `octopus-payment-method` | `DIRECT_DEBIT` or `NON_DIRECT_DEBIT` | How you pay |

If the website doesn't show the tariff codes, the account API does: `GET /v1/accounts/<account number>/` (with your API key) lists each meter's agreements with their tariff codes and dates. That needs a key, so use it only to look the codes up; HA never needs it. When a tariff changes (a new fix, or a move to Agile), update the field and redeploy.

In **Settings → Dashboards → Energy**, set each fuel's cost to *Use an entity with current price* and choose its *Octopus … unit rate* sensor. The Energy dashboard has no field for standing charges, so its costs leave them out.

### Custom Integrations
The `homeassistant` role installs the custom integrations listed in `homeassistant_custom_components` (`roles/homeassistant/defaults/main.yml`) into `config/custom_components/`, instead of HACS. A custom integration runs inside HA with access to everything HA holds (tokens, other integrations' credentials, history), so a malicious or compromised update could read all of it. Each one is therefore pinned to a release tag **and** to the sha256 of that tag's source archive. If GitHub serves anything else, because the tag moved or the archive changed, the download fails its checksum and the deploy stops before anything is installed.

| Integration | Repo | For |
|---|---|---|
| `andersen_ev` | [HA-AndersenEV/hassio-andersen-ev](https://github.com/HA-AndersenEV/hassio-andersen-ev) | Andersen EV charger: energy, power, charging status and controls, via Andersen's Konnect cloud |

**How it's installed:** the archive is downloaded to `services/homeassistant/custom-components-src/` and checked. Only `custom_components/<name>/` is unpacked from it, without its tests, and then copied in with `rsync --delete`, so files a release drops are removed too. HA restarts only when the installed files change. After the restart, the deploy checks HA's log for errors from the integration, as it does for the managed config.

**Setup (Andersen EV):** after `make deploy`, go to **Settings → Devices & services → Add integration → Andersen EV** and sign in with your Andersen account. HA stores that password in `.storage/core.config_entries`, as it does for every integration, and so it is also in HA's backups. Give the account a unique password, kept in 1Password. HA can then start and stop charging, so anyone with an HA admin login can too. To show the charger in **Settings → Dashboards → Energy**, add its total energy sensor (kWh) under *Individual devices*.

**Upgrading:**
1. Read the changes between the pinned tag and the new one: `https://github.com/<repo>/compare/<old>...<new>`.
2. Hash the new tag's archive, and change `version` and `sha256` together in a PR:
   ```bash
   curl -fsSL https://github.com/<repo>/archive/refs/tags/<new>.tar.gz | shasum -a 256
   ```
3. Run `make deploy`. If the new release logs errors, the deploy fails and names them. Put the previous `version` and `sha256` back and redeploy to roll back.

The integration's Python requirements must already be in the HA image (HA 2026.12 includes them for this one), or HA installs them from PyPI on every start without a pinned version. Check before adding an integration. Taking an entry out of the list doesn't uninstall it. Remove the integration in the HA UI first, then delete its `custom_components/<name>` directory.

### Onboard Radios (Bluetooth / Wi-Fi)
The rack is wired, so onboard Bluetooth and Wi-Fi are disabled on every Pi by default (`group_vars/pis/vars.yml`):

```yaml
bluetooth_enabled: false
wifi_enabled: false
```

When disabled, the `common` role adds `dtoverlay=disable-bt` / `dtoverlay=disable-wifi` to a managed block in `config.txt` (so the firmware never brings the radio up), stops and disables the `hciuart` and `bluetooth` services, and the Home Assistant container is deployed without the host D-Bus mount.

To re-enable a radio on a single Pi, set the variable on that host in `inventory.yml`, then push the inventory and deploy:

```yaml
pis:
  hosts:
    pi02:
      ansible_host: 192.168.1.51
      ansible_user: admin
      bluetooth_enabled: true
```

```bash
make inventory-push
make check    # expect the config.txt block, services and HA compose to change
make deploy   # the Pi reboots to apply the config.txt change
```

To re-enable on every Pi instead, change the default in `group_vars/pis/vars.yml`.

After re-enabling Bluetooth, re-add the Bluetooth integration in Home Assistant (Settings → Devices & services). It may then ask for extra permissions (`cap_add: [NET_ADMIN, NET_RAW]`) for full adapter control. Note that this grants the container control over the host's network configuration, because it uses host networking.

> **Safety check:** the playbook refuses to disable Wi-Fi on a host whose default route is over a `wl*` interface, so a Wi-Fi-connected Pi can't be stranded. Set `wifi_enabled: true` for that host, or move it to Ethernet first.

### k3s Cluster
Hosts in the `k3s_nodes` inventory group are for the k3s cluster, and run k3s **instead of** Docker. Servers (the control plane, which also runs workloads) go in its child group `k3s_servers`. See `inventory.yml.example`. Only a single server is supported so far; agents are not.

#### What gets installed
`roles/k3s` uses k3s's **official installer**, but never lets it download anything. Instead, the role downloads three files from the k3s release, each checked against a sha256 pinned in `group_vars/pis/vars.yml` before it is moved into place:

| File | From | Pinned as |
| :--- | :--- | :--- |
| `install.sh` | the release tag in the k3s repo (not `get.k3s.io`, which serves whatever is on the main branch) | `k3s_install_script_sha256` |
| `k3s-arm64` | release asset | `k3s_binary_sha256_arm64` |
| `k3s-airgap-images-arm64.tar.zst` | release asset | `k3s_airgap_images_sha256_arm64` |

The installer then runs with `INSTALL_K3S_SKIP_DOWNLOAD=true`. It writes upstream's systemd unit, the `kubectl`/`crictl`/`ctr` links and `k3s-uninstall.sh`, and starts k3s. It runs only on a first install or when one of the three files changes, so a routine deploy never restarts k3s. A config change restarts k3s through a handler.

The **image bundle** matters because k3s's own system images (Traefik, CoreDNS, metrics-server and others) are otherwise pulled from Docker Hub **by tag**, which this repo doesn't allow for anything else. k3s imports the bundle when it starts, so those images come from the checksummed file, and the node makes no registry pulls for them.

#### Configuration and why
`/etc/rancher/k3s/config.yaml` (from `roles/k3s/templates/config.yaml.j2`, mode 0600):

| Setting | Why |
| :--- | :--- |
| `cluster-init: true` | Embedded **etcd** instead of SQLite: the datastore production Kubernetes uses, with built-in snapshots and a path to a 3-server control plane. etcd needs a majority of servers up, so go from 1 server to 3, never 2. |
| `token-file` | The cluster token comes from 1Password (`k3s-token`) into `/etc/rancher/k3s/token` (0600). It's never in the environment (the installer copies `K3S_*` variables into the unit's env file), never logged, and never shown in `--diff`. |
| `write-kubeconfig-mode: "0600"` | The admin kubeconfig on the node is cluster-admin, so only root can read it. |
| `secrets-encryption: true` | Secrets are encrypted in etcd, and so in snapshots too. Check with `sudo k3s secrets-encrypt status`. |
| `protect-kernel-defaults: true` | kubelet refuses to start rather than silently change kernel settings. The role sets the four it needs in `/etc/sysctl.d/90-kubelet.conf` (from the k3s hardening guide). |
| `flannel-backend: wireguard-native` | Pod traffic between nodes is encrypted and authenticated. Plain VXLAN (the default) accepts packets from anyone on the LAN. Chosen from day one, because changing it on a running cluster is disruptive. |
| `etcd-snapshot-*` | Snapshots every 12 hours, keeping 5, in `/var/lib/rancher/k3s/server/db/snapshots` (0700). |
| Pod Security Admission (`psa.yaml`) | Namespaces without their own labels **enforce** `baseline`, which rejects privileged pods and host access, and **warn** and **audit** at `restricted`. `kube-system` is exempt. |
| Audit log (`audit-policy.yaml`) | Who did what, at **Metadata** level: no request or response bodies, so no Secret values. Lease renewals and health checks are left out. Written to `/var/lib/rancher/k3s/server/logs/audit.log` (0600), rotated at 100 MB, keeping 10 files for up to 30 days. |

Swap (Raspberry Pi OS's zram) can stay on: k3s runs kubelet with `FailSwapOn=false`, and pods don't use swap.

`k3s check-config` reports `CONFIG_IP_NF_FILTER`, `CONFIG_IP_NF_NAT` and `CONFIG_IP_NF_TARGET_MASQUERADE` as missing. Raspberry Pi OS (trixie) builds its kernel with nftables only, and k3s uses the host's nftables-backed `iptables`, so those legacy options aren't needed. Pod, Service and Ingress traffic was tested end to end.

#### Ports
| Port | Used by | Access |
| :--- | :--- | :--- |
| 6443/tcp | Kubernetes API | Client certificate or token required (anonymous requests get 401) |
| 10250/tcp | kubelet | Authenticated |
| 2379-2380/tcp | etcd (client, peer) | TLS with a client certificate required |
| 51820/udp | WireGuard between nodes | WireGuard keys |
| 80, 443/tcp | Traefik ingress (via ServiceLB) | Whatever each Ingress exposes; returns 404 for unrouted paths |
| 30000-32767/tcp | NodePort Services | Only if one is created |

#### Using the cluster
```bash
make kubeconfig                         # fetch, save to 1Password, write ~/.kube/pi-rack.yaml (0600)
export KUBECONFIG=~/.kube/pi-rack.yaml
kubectl get nodes
k9s                                     # terminal UI
```
`make kubeconfig` fetches the admin kubeconfig over SSH into a private temporary directory, which is removed however the recipe ends. `scripts/kubeconfig-rewrite` points it at the server's address and renames it `pi-rack`. The target then checks it against the API and stores it as the 1Password document `pi-rack kubeconfig`, which is the source of truth, plus the local copy. It's never printed. `make kubeconfig-pull` restores the local copy from 1Password, for example on a rebuilt Mac.

**Know what it is:** a cluster-admin **client certificate**. Kubernetes can't revoke a single certificate, so if it leaks, the only fix is rotating the cluster's CA (`k3s certificate rotate-ca`). Keep it out of shared machines and repositories (`.gitignore` blocks `*kubeconfig*` and `k3s.yaml` as a backstop).

**macOS:** non-Apple programs, such as Homebrew's `kubectl`, `k9s` and `helm`, or any Python not shipped with macOS, can reach LAN addresses only if the terminal app they run in has **Local Network** access (System Settings → Privacy & Security → Local Network). Without it they fail with `no route to host`, while Apple's own `curl`, `ping` and `ssh` still work. That's why Ansible, which connects with `ssh`, is unaffected.
- The first connection from a newly installed terminal app fails while macOS asks for the permission. Allow it, then try again.
- Some terminals run shells under a helper process outside the app; iTerm's session-restoration helper, `iTermServer`, is one. macOS may treat the helper as the app, so programs can stay blocked even when the terminal is switched on in that list. Quick test: if `kubectl ... get --raw /version` gets `Unauthorized` in one terminal app and `no route to host` in another, that's the cause.

#### Snapshots and restore
```bash
sudo k3s etcd-snapshot save --name before-change   # on the server, before anything risky
sudo k3s etcd-snapshot ls
```
Restoring (`k3s server --cluster-reset --cluster-reset-restore-path=<snapshot>`) needs the **same token** the snapshot was taken with, which is why `k3s-token` lives in 1Password. Snapshots are stored on the node only, so a lost SSD loses them too. Copying them off the node, encrypted at the destination, is future work.

#### Upgrading k3s
Renovate opens a PR when a new k3s release is published, one minor version at a time (Kubernetes doesn't support skipping minors). It can only change `k3s_version`, so the PR fails closed: the deploy stops at the first download whose checksum doesn't match. To finish it:
1. Read the release notes, and the changes to the installer between the two tags: `https://github.com/k3s-io/k3s/compare/<old>...<new>` (filter to `install.sh`).
2. Get the three sha256 values **three ways** and check they agree:
   ```bash
   V='v1.37.4+k3s1'
   gh release download "$V" -R k3s-io/k3s -p k3s-arm64 -p k3s-airgap-images-arm64.tar.zst -p sha256sum-arm64.txt
   curl -fsSLO "https://raw.githubusercontent.com/k3s-io/k3s/${V/+/%2B}/install.sh"
   curl -fsSLO "https://raw.githubusercontent.com/k3s-io/k3s/${V/+/%2B}/install.sh.sha256sum"
   shasum -a 256 k3s-arm64 k3s-airgap-images-arm64.tar.zst install.sh   # 1. computed locally
   cat sha256sum-arm64.txt install.sh.sha256sum                         # 2. published by k3s
   gh api "repos/k3s-io/k3s/releases/tags/$V" --jq '.assets[] | "\(.digest) \(.name)"'   # 3. GitHub's record (release assets)
   ```
3. Put the three values in `group_vars/pis/vars.yml` on the Renovate branch, then merge.
4. On the server, `sudo k3s etcd-snapshot save --name pre-upgrade`, then `make deploy`. The changed files re-run the installer, which restarts k3s on the new binary.

#### Uninstalling
`sudo /usr/local/bin/k3s-uninstall.sh` on the node removes k3s and its data, including the snapshots, so copy any you want first. Taking the host out of `k3s_nodes` (and the role with it) installs Docker again on the next deploy.

#### Docker on k3s nodes

**Why there's no Docker:** k3s brings its own container runtime (containerd), so Docker on the same host would be a second runtime with its own images, which `kubectl` and `crictl` can't see. Docker also sets the firewall's `FORWARD` policy to `DROP` when it starts, a known cause of broken pod traffic between nodes.

**What the docker role does on a k3s node** (`roles/docker/tasks/remove.yml`):
1. If Docker has **any** containers, running or stopped, it stops the play. Removing Docker deletes `/var/lib/docker`, so a host that runs services and was added to the group by mistake keeps its data.
2. It purges the Docker packages, then removes Docker's apt source and signing key, `/etc/docker`, `/var/lib/docker`, Docker's `/var/lib/containerd`, and the `docker` group.
3. It reboots, which clears Docker's firewall chains and the `DROP` policy, since nothing saves them.

Each step does nothing once Docker is gone, so later deploys report no changes. **To undo**, take the host out of `k3s_nodes`: the next deploy installs Docker again. `make versions` skips k3s nodes, since they have no Docker.

### Time Synchronisation
The `chrony` role replaces `systemd-timesyncd` (the two packages conflict, so installing chrony removes it). Sources, in order of preference:

1. **LAN timeserver**: stratum 1 from GPS/PPS, marked `prefer` and polled every 16–64 s. Set its hostname in `inventory.yml` (kept out of git):
   ```yaml
   pis:
     vars:
       chrony_primary_server: timeserver.example.com
   ```
   A hostname rather than an IP, so [NTS](https://www.rfc-editor.org/rfc/rfc8915) can be enabled later: NTS checks the server's TLS certificate against its name.
2. **NPL** (`ntp1`/`ntp2.npl.co.uk`): the UK's national measurement lab, stratum 1.
3. **Debian pool**: up to two servers, as a last resort.

chrony doesn't treat this as a strict failover list. It compares all sources, discards any that disagree with the majority, and syncs to the best of the rest. `prefer` makes that the LAN server whenever it agrees, so a faulty primary (e.g. GPS jamming) is outvoted rather than followed. Servers offered by DHCP (option 42) are added too, via NetworkManager's dispatcher writing to `/run/chrony-dhcp`.

The Pis don't serve NTP themselves (no `allow` directive), and `chronyc` only listens on localhost. To check:

```bash
chronyc sources -v    # '*' = selected source, '+' = combined, '-' = not combined, 'x' = falseticker
chronyc tracking      # current offset, frequency error and root distance
```

To roll back to timesyncd: revert the change and run `sudo apt install systemd-timesyncd` on each Pi (apt removes chrony as it does so).

## Repository Structure
- `group_vars/pis/vault.yml.tpl`: Template for secret injection from 1Password.
- `roles/common`: OS updates, hardening, cgroups, and user setup.
- `roles/chrony`: Time synchronisation against the LAN timeserver, with NPL and the Debian pool as backups.
- `roles/docker`: Docker repository and package installation, or removal on k3s nodes.
- `roles/k3s`: k3s server from the pinned official installer, binary and system image bundle, with its hardening config.
- `scripts/kubeconfig-rewrite`: Points the k3s admin kubeconfig at the server, for `make kubeconfig`.
- `roles/elasticsearch`: Elasticsearch and Grafana PDC Agent deployment.
- `roles/tailscale`: Tailscale subnet router and exit node configuration.
- `roles/tls`: Let's Encrypt certificate issuance via Gandi DNS-01 (plus an RSA certificate for the Glow display's broker), with automatic renewal.
- `roles/homeassistant`: Home Assistant container deployment, with YAML packages for the Glow display sensors and Octopus prices.
- `roles/mosquitto`: MQTT broker for the Glow display, with its TLS listener, firewall rules and certificate renewal hook.
- `.github/workflows/lint.yml`: CI linting via `ansible-lint`.

## License
MIT
