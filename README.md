# ForgeVPS

A Discord bot that turns a single Linux host running **LXD** or **Incus** into a
small VPS platform, driven entirely by **prefix commands** (no slash commands).
Users deploy isolated system containers with real CPU/RAM/disk limits, connect
over SSH through tunnels, and manage everything from an interactive panel.

ForgeVPS is an independent project built from scratch - it shares no code with
any other VPS bot.

## Features

- **Prefix commands only** - one configurable prefix (default `!`), no
  application commands are registered anywhere.
- **Local node only** - auto-detects `incus` or `lxd`; containers are created
  on the same host. No remote/multi-node mode by design.
- **Fast creation** - `lxc launch` downloads-and-caches a missing image by
  itself (no separate pre-pull step), the disk limit and IP discovery run in
  parallel, and deployment time is measured with `time.perf_counter()`; the
  real value is shown in Discord.
- **Verified OS catalog** - every supported image is verified against the
  backend in parallel (cached locally or confirmed on the remote image
  server); only verified images are offered to users.
- **Honest reporting** - no step fakes success: failures raise, are recorded in
  the database and are shown to the user with the actual error text.
- **Credentials stay private** - root passwords are sent as direct messages,
  never printed in channels and never written to logs.

## Supported images

| Key | System |
| --- | --- |
| `ubuntu20` | Ubuntu 20.04 LTS |
| `ubuntu22` | Ubuntu 22.04 LTS |
| `ubuntu24` | Ubuntu 24.04 LTS |
| `ubuntu25` | Ubuntu 25.10 |
| `ubuntu26` | Ubuntu 26.04 |
| `debian11` / `debian12` / `debian13` | Debian 11 / 12 / 13 |
| `alpine320` / `alpine321` | Alpine 3.20 / 3.21 |
| `rocky9` | Rocky Linux 9 |
| `alma9` | AlmaLinux 9 |
| `opensuse15` | openSUSE 15.6 |
| `centos9` | CentOS Stream 9 |

Run `!node` to see which images are verified on your node right now.

## Requirements

- Ubuntu 22.04+, Debian 12+ or a similar distribution with `apt`
- root access, 2 GB+ RAM (4 GB recommended), x86_64 or aarch64
- LXD or Incus (the installer installs one automatically when missing)
- A Discord application with a bot token and **MESSAGE CONTENT INTENT**
  enabled in the Developer Portal (Bot -> Privileged Gateway Intents)
- Your Discord user ID (enable Developer Mode, right-click yourself, Copy ID)

## Install

```bash
git clone https://github.com/hhtfjs-eng/forgevps /opt/forgevps
cd /opt/forgevps
sudo bash install.sh
```

The installer clears the screen and asks exactly three questions, keeping
previous answers as defaults, so re-running it never destroys your
configuration:

1. Discord bot token (pasted input is hidden)
2. Main administrator Discord user ID
3. Command prefix (default `!`)

It then writes `/opt/forgevps/.env` and `/root/.env` (both mode `600`),
creates the Python virtualenv, installs the `forgevps.service` systemd unit
and prints a summary that reflects the *actual* result of every check.

**Every dependency is installed automatically, with no prompts:** the
Incus/LXD backend (apt Incus first, snap LXD as fallback), `python3` +
`python3-venv`, and the pip requirements. Steps that are already satisfied
are skipped entirely - a re-run on a configured host finishes in seconds.
The LXD/Incus daemon is started and initialised automatically; if it cannot
be reached the install still completes and the exact fix commands are
printed. Images are not pre-pulled: the first `!create` for an OS downloads
its image once and caches it locally, so the installer stays fast.

## Commands

### User commands

| Command | Description |
| --- | --- |
| `!help` | Show all commands |
| `!create [os] [ram] [cpu] [disk_gb] [days] [@user]` | Deploy a new VPS (defaults: `ubuntu24 1024 1 10` + configured expiry) |
| `!list` | List your VPS |
| `!manage <id>` | Interactive control panel (buttons below) |
| `!info <id>` | Detailed VPS information |
| `!start <id>` / `!stop <id>` / `!restart <id>` | Power management |
| `!reinstall <id>` | Rebuild the container, new root password via DM |
| `!delete <id>` | Delete a VPS (button confirmation) |
| `!password <id>` | Root password via DM |
| `!ssh <id> [info\|tunnel\|sshx]` | Access info, restart Pinggy tunnel, get SSHX link |
| `!stats [id]` | Live CPU/RAM/disk usage measured from the backend |
| `!status` | Bot and node status |
| `!health [id]` | AI health agent report |
| `!node` | Node resources + verified image catalog |

**How `!create` reads its arguments** (example: `!create ubuntu24 1 1 1 30 @user`):

- RAM numbers `<= 32` are interpreted as GB (`1` = 1024 MB); anything larger
  is already MB. Out-of-range values are clamped into the allowed limits and
  the applied specification is shown before deployment starts.
- `@user` (admins only) creates the VPS **for that user**: it becomes their
  VPS (`!list`, `!manage`, expiry DMs all belong to them) and the
  credentials DM goes to them, never to a channel. Without `@user` the VPS
  belongs to whoever ran the command.
- In the example above the result is: Ubuntu 24.04, 1 GB RAM, 1 vCPU,
  5 GB disk (the allowed minimum), 30 days, owned by `@user`.

### Admin commands

| Command | Description |
| --- | --- |
| `!admin add @user` / `!admin remove @user` / `!admin list` | Manage admins |
| `!admin renew <id> <days>` | Extend expiration (restarts suspended VPS) |
| `!admin start\|stop\|restart\|reinstall\|delete <id>` | Operate on any VPS |
| `!admin backup` | Online SQLite backup to `/var/lib/forgevps/backups/` |
| `!admin cleanup` | Run expiration suspension + purge now |
| `!admin node` | Detailed node statistics |
| `!admin version` | Show version |

## The `!manage` panel

Fixed four-row button layout; **every** callback verifies that the invoker
owns the VPS or is an admin before doing anything:

| Row | Buttons |
| --- | --- |
| 1 | 🔄 Reinstall · ▶️ Start · ⏸️ Stop · 🔁 Restart · 📊 Stats |
| 2 | 🔑 Password (sent via DM) |
| 3 | 🔐 SSH info · 🌐 SSHX · 🔄 Tunnel (Pinggy restart) |
| 4 | 🩺 AI Health · 🗑️ Delete VPS · 🔄 Refresh |

The panel shows the VPS number, container name, node name, resources,
expiration time, live usage measured at render time, Pinggy tunnel status and
the latest AI health check.

## Integrations

- **SSH** - provisioned per OS family (apt / apk / dnf / zypper), root login
  with password enabled, and verified by checking that `sshd` is actually
  running before `ssh_ready` is set.
- **Pinggy** - a TCP tunnel from the container's port 22 to a public
  `*.a.pinggy.io` host/port parsed from the real tunnel output; the AI agent
  restarts it when it dies.
- **SSHX** - browser terminal started inside the container; the real share URL
  from its log is stored and shown.
- **Cloudflare (optional)** - set `CLOUDFLARE_QUICK=true` for trycloudflare
  quick tunnels or provide `CLOUDFLARE_TUNNEL_TOKEN` for a named tunnel.
- **AI health agent** - probes every running VPS on a schedule (container
  state, sshd, tunnel processes), attempts repairs (start container, restart
  sshd, restart tunnels) with a per-VPS cooldown, and records every finding in
  the `health_checks` table.

## Configuration

All settings live in `/opt/forgevps/.env` (mode `600`, also synced to
`/root/.env`); see `.env.example` for the full reference. Highlights:
`DISCORD_TOKEN`, `BOT_PREFIX`, `MAIN_ADMIN_ID`, `SERVER_IP` (leave empty on
IPv6-only or NAT hosts), `STORAGE_POOL`, `LXD_BACKEND=auto|incus|lxd`,
`MAX_VPS_PER_USER`, `DEFAULT_EXPIRY_DAYS`, `PURGE_AFTER_DAYS`,
`TUNNEL_ENABLED`, `AI_AGENT_*`.

Real environment variables override file values.

## Expiration

VPS that reach `expiration_at` are stopped and marked suspended (owners get a
DM). After `PURGE_AFTER_DAYS` days beyond expiration they are deleted together
with their container. Admins renew with `!admin renew`.

## Architecture

```
bot/
├── main.py           # entry point, bot setup, background tasks
├── config.py         # validated configuration loading
├── database/         # aiosqlite layer, migrations, models
├── core/             # container backend, deployment, monitoring, expiry
├── integrations/     # ssh, sshx, pinggy, cloudflare, ai_health
├── ui/               # embeds, buttons, manage view
└── commands/         # create, manage, ssh, utility, admin (prefix cogs)
```

## Development

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
pytest
```

The test suite (50 tests) covers configuration validation, argument parsing,
migrations, models and the deployment service using a fake container backend
- no real LXD required.

## License

MIT - see [LICENSE](LICENSE).
