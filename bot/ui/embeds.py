"""Discord embed builders for ForgeVPS.

Builders are pure: they receive already-collected real data and never
invent values. Missing values are rendered as 'unavailable'/'unknown'.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import discord

PRIMARY = 0x7C3AED
OK = 0x22C55E
WARN = 0xF59E0B
ERR = 0xEF4444
INFO = 0x38BDF8


def _field(embed: discord.Embed, name: str, value, inline: bool = True) -> None:
    text = str(value) if value not in (None, "") else "unavailable"
    embed.add_field(name=name, value=text[:1024], inline=inline)


def error_embed(title: str, detail: str = "") -> discord.Embed:
    embed = discord.Embed(title=title, color=ERR)
    if detail:
        embed.description = f"```{detail[:1700]}```"
    return embed


def info_embed(title: str, body: str = "") -> discord.Embed:
    embed = discord.Embed(title=title, color=INFO, description=body or None)
    return embed


def help_embed(prefix: str) -> discord.Embed:
    embed = discord.Embed(
        title="ForgeVPS - prefix commands",
        description=(
            f"Deploy and manage personal VPS containers on this node. "
            f"All commands use the prefix `{prefix}` (no slash commands)."
        ),
        color=PRIMARY,
    )
    embed.add_field(
        name="Information",
        value=(
            f"`{prefix}help` - this help\n"
            f"`{prefix}status` - node and bot status\n"
            f"`{prefix}node` - node resources and verified OS images\n"
            f"`{prefix}stats [id]` - real resource usage of a VPS\n"
            f"`{prefix}health [id]` - AI health agent status"
        ),
        inline=False,
    )
    embed.add_field(
        name="Your VPS",
        value=(
            f"`{prefix}create [os] [ram] [cpu] [disk] [days] [@user]` - deploy a VPS\n"
            f"     ram <=32 = GB (1 = 1024MB); @user = assign owner (admins only)\n"
            f"`{prefix}list` - list your VPS\n"
            f"`{prefix}manage <id>` - interactive control panel\n"
            f"`{prefix}info <id>` - VPS details\n"
            f"`{prefix}start <id>` / `{prefix}stop <id>` / `{prefix}restart <id>`\n"
            f"`{prefix}reinstall <id>` - rebuild the container\n"
            f"`{prefix}delete <id>` - remove the VPS (confirmation)\n"
            f"`{prefix}password <id>` - root password via DM\n"
            f"`{prefix}ssh <id> [info|tunnel|sshx]` - SSH access info"
        ),
        inline=False,
    )
    embed.add_field(
        name="Admin",
        value=(
            f"`{prefix}admin add @user` / `{prefix}admin remove @user` / `{prefix}admin list`\n"
            f"`{prefix}admin renew <id> <days>` / `{prefix}admin <start|stop|restart|reinstall|delete> <id>`\n"
            f"`{prefix}admin backup` / `{prefix}admin cleanup` / `{prefix}admin node` / `{prefix}admin version`"
        ),
        inline=False,
    )
    embed.set_footer(text="ForgeVPS - local node container hosting")
    return embed


def catalog_embed(catalog, prefix: str, backend, storage_pool: str) -> discord.Embed:
    available = catalog.available()
    embed = discord.Embed(
        title="Verified OS images",
        description=(
            "Only images verified against the backend are listed. "
            f"Deploy with `{prefix}create <key> [ram] [cpu] [disk_gb] [days] [@user]`."
        ),
        color=PRIMARY,
    )
    ok_lines: List[str] = []
    un_lines: List[str] = []
    for key, meta in sorted(_all_images().items()):
        if key in available:
            ok_lines.append(f"`{key}` - {meta['label']}")
        else:
            un_lines.append(f"`{key}` - {meta['label']}")
    embed.add_field(
        name=f"Available ({len(ok_lines)})",
        value="\n".join(ok_lines) or "none verified yet",
        inline=False,
    )
    if un_lines:
        embed.add_field(
            name=f"Not verified ({len(un_lines)})",
            value="\n".join(un_lines),
            inline=False,
        )
    embed.set_footer(
        text=f"backend: {backend} | storage pool: {storage_pool or 'auto'}"
        + (f" | checked {catalog.refreshed_at[:19]}" if catalog.refreshed_at else " | checking...")
    )
    return embed


def _all_images():
    from ..core.resources import SUPPORTED_IMAGES

    return SUPPORTED_IMAGES


def created_embed(vps, image_label: str, elapsed_ms: int, node_name: str,
                  expires_text: str, owner_mention: str = "") -> discord.Embed:
    seconds = elapsed_ms / 1000.0
    embed = discord.Embed(
        title=f"VPS #{vps.id} deployed",
        description=(
            f"Container `{vps.container_name}` is running on node **{node_name}**.\n"
            f"Deployment took **{seconds:.2f}s** (measured with a monotonic clock)."
        ),
        color=OK if elapsed_ms < 5000 else WARN,
    )
    _field(embed, "Image", image_label)
    if owner_mention:
        _field(embed, "Owner", owner_mention)
    _field(embed, "Resources", vps.config_text)
    _field(embed, "Expires", expires_text)
    _field(embed, "SSH", "installing in background - you will get a DM")
    if owner_mention:
        embed.set_footer(
            text=f"Credentials were sent to {owner_mention} by DM. "
                 "Use !manage for the control panel."
        )
    else:
        embed.set_footer(text="Credentials were sent to your DMs. Use !manage for the control panel.")
    return embed


def access_lines(vps, tunnels: List[Dict], public_ip: str) -> List[str]:
    lines: List[str] = []
    pinggy = next((t for t in tunnels if t["kind"] == "pinggy" and t["status"] == "active"), None)
    if pinggy and pinggy.get("host") and pinggy.get("port"):
        lines.append(f"**Pinggy:** `ssh root@{pinggy['host']} -p {pinggy['port']}`")
    else:
        lines.append("**Pinggy:** not active")
    sshx = next((t for t in tunnels if t["kind"] == "sshx" and t["status"] == "active"), None)
    if sshx and sshx.get("url"):
        lines.append(f"**SSHX:** {sshx['url']}")
    else:
        lines.append("**SSHX:** not active")
    cf = next((t for t in tunnels if t["kind"] == "cloudflare" and t["status"] == "active"), None)
    if cf:
        lines.append(f"**Cloudflare:** {cf.get('url') or 'named tunnel active'}")
    if public_ip:
        lines.append(f"**Public IP:** `{public_ip}` (container IP is NATed; use a tunnel)")
    else:
        lines.append("**Public IP:** unknown")
    return lines


def credentials_embed(vps, password: str, tunnels: List[Dict], public_ip: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"VPS #{vps.id} credentials - {vps.os}",
        description="Keep this private. Do not share this message.",
        color=OK,
    )
    _field(embed, "Container", vps.container_name)
    _field(embed, "Root password", f"||{password}||")
    embed.add_field(
        name="Access",
        value="\n".join(access_lines(vps, tunnels, public_ip)) or "unavailable",
        inline=False,
    )
    embed.set_footer(text="Never post the password in a channel.")
    return embed


def manage_embed(
    vps,
    node_name: str,
    public_ip: str,
    usage_line: Optional[str],
    usage_error: str = "",
    tunnels: Optional[List[Dict]] = None,
    health: Optional[Dict] = None,
    expires_text: str = "",
) -> discord.Embed:
    tunnels = tunnels or []
    embed = discord.Embed(
        title=f"VPS #{vps.id} control panel",
        description=f"Container `{vps.container_name}` on node **{node_name}**",
        color=OK if vps.status == "running" and not vps.suspended else WARN,
    )
    _field(embed, "Image", vps.os)
    _field(embed, "Resources", vps.config_text)
    _field(embed, "Status", f"{vps.status}" + (" (suspended)" if vps.suspended else ""))
    _field(embed, "Expires", expires_text or "unknown")
    if usage_line:
        embed.add_field(name="Live usage (measured now)", value=usage_line, inline=False)
    elif usage_error:
        embed.add_field(name="Live usage", value=f"unavailable ({usage_error[:120]})", inline=False)
    else:
        embed.add_field(name="Live usage", value="not measured yet", inline=False)

    pinggy = next((t for t in tunnels if t["kind"] == "pinggy"), None)
    sshx = next((t for t in tunnels if t["kind"] == "sshx"), None)
    cf = next((t for t in tunnels if t["kind"] == "cloudflare"), None)
    tunnel_lines = [
        f"Pinggy: {_tunnel_text(pinggy)}",
        f"SSHX: {_tunnel_text(sshx)}",
        f"Cloudflare: {_tunnel_text(cf)}",
    ]
    embed.add_field(name="Tunnels", value="\n".join(tunnel_lines), inline=False)

    if health:
        details = health.get("details") or "none"
        actions = health.get("actions") or ""
        text = f"**{health['status']}** at {str(health['created_at'])[:19].replace('T', ' ')} UTC"
        if details:
            text += f"\nfindings: `{details}`"
        if actions:
            text += f"\nlast actions: `{actions[:150]}`"
    else:
        text = "no check recorded yet (agent runs every 90s)"
    embed.add_field(name="AI health", value=text, inline=False)
    embed.set_footer(text=f"SSH ready: {'yes' if vps.ssh_ready else 'provisioning...'}")
    return embed


def _tunnel_text(row: Optional[Dict]) -> str:
    if row is None:
        return "not configured"
    status = row.get("status", "unknown")
    if status == "active":
        if row.get("kind") == "pinggy" and row.get("host"):
            return f"active - {row['host']}:{row['port']}"
        return f"active - {row.get('url') or 'running'}"
    return status


def stats_embed(vps, stats: Dict, node_name: str) -> discord.Embed:
    from .monitoring_helpers import fmt_bytes

    embed = discord.Embed(
        title=f"VPS #{vps.id} live statistics",
        description=f"Container `{vps.container_name}` on node **{node_name}**",
        color=INFO,
    )
    _field(embed, "Status", stats.get("status"))
    cpu_pct = stats.get("cpu_pct")
    cpu_text = f"{cpu_pct}%" if cpu_pct is not None else "unavailable"
    _field(embed, "CPU", f"{cpu_text} of {stats.get('cpu_cores_limit', '?')} core(s)")
    mem_used = stats.get("mem_used")
    mem_limit = stats.get("mem_limit")
    mem_text = (
        f"{fmt_bytes(mem_used)} / {fmt_bytes(mem_limit)}"
        if mem_used is not None and mem_limit else "unavailable"
    )
    _field(embed, "Memory", mem_text)
    disk_used = stats.get("disk_used")
    disk_limit = stats.get("disk_limit")
    disk_text = (
        f"{fmt_bytes(disk_used)} / {fmt_bytes(disk_limit)}"
        if disk_used is not None and disk_limit else "unavailable"
    )
    _field(embed, "Disk", disk_text)
    _field(embed, "Uptime", stats.get("uptime"))
    addresses = stats.get("addresses") or []
    _field(embed, "Container IP", ", ".join(addresses) if addresses else "no address")
    return embed


def health_embed(vps, result: Dict, latest: Optional[Dict]) -> discord.Embed:
    status = result.get("status", "unknown")
    color = OK if status == "ok" else WARN
    embed = discord.Embed(
        title=f"AI health - VPS #{vps.id}",
        description=f"Probe result: **{status}**",
        color=color,
    )
    issues = result.get("issues") or []
    _field(embed, "Issues found", ", ".join(issues) if issues else "none")
    if latest:
        _field(embed, "Last recorded check", str(latest.get("created_at", ""))[:19].replace("T", " "))
        if latest.get("actions"):
            embed.add_field(name="Last actions", value=latest["actions"][:1024], inline=False)
    return embed


def list_embed(rows: List[Dict], owner_name: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"VPS list for {owner_name}",
        color=PRIMARY,
    )
    if not rows:
        embed.description = "No VPS yet. Create one with `!create`."
        return embed
    from .monitoring_helpers import fmt_expiry

    lines = []
    for row in rows[:25]:
        suspended = " (suspended)" if row["suspended"] else ""
        lines.append(
            f"**#{row['id']}** `{row['container_name']}` {row['os']} - "
            f"{row['ram_mb']}MB/{row['cpu']}c/{row['disk_gb']}GB - "
            f"{row['status']}{suspended} - expires {fmt_expiry(row.get('expiration_at'))}"
        )
    embed.description = "\n".join(lines)[:4000]
    return embed


def info_embed_vps(
    vps, node_name: str, public_ip: str, tunnels: List[Dict],
    health: Optional[Dict], expires_text: str, deployment_text: str,
) -> discord.Embed:
    embed = manage_embed(
        vps, node_name, public_ip, None,
        tunnels=tunnels, health=health, expires_text=expires_text,
    )
    embed.title = f"VPS #{vps.id} details"
    embed.add_field(name="Deployment time", value=deployment_text, inline=True)
    embed.add_field(name="Reinstalls", value=str(vps.reinstall_count), inline=True)
    return embed


def node_embed(backend, pool: str, mem: Dict, load: Dict, storage: Dict,
               catalog, counts: Dict) -> discord.Embed:
    from .monitoring_helpers import fmt_bytes

    embed = discord.Embed(title="Local node", color=PRIMARY)
    _field(embed, "Backend", backend)
    _field(embed, "Storage pool", pool or "unavailable")
    if storage.get("total"):
        text = f"{fmt_bytes(storage.get('used') or 0)} used / {fmt_bytes(storage['total'])} total"
    else:
        text = "usage not reported by backend"
    _field(embed, "Pool space", text)
    if mem.get("total"):
        _field(embed, "Host RAM", f"{fmt_bytes(mem['available'])} free of {fmt_bytes(mem['total'])}")
    _field(embed, "Load", f"{load.get('load1', '?')} / {load.get('load5', '?')} / {load.get('load15', '?')} on {load.get('cores', '?')} cores")
    _field(embed, "VPS", f"{counts.get('running', 0)} running / {counts.get('total', 0)} total")
    avail = catalog.available()
    _field(embed, "Verified images", f"{len(avail)} of {len(_all_images())}")
    return embed


def status_embed(backend, pool: str, db_path: str, version: str, counts: Dict,
                 latency_ms: float) -> discord.Embed:
    embed = discord.Embed(title="ForgeVPS status", color=PRIMARY)
    _field(embed, "Bot", f"v{version}, latency {latency_ms:.0f} ms")
    _field(embed, "Backend", backend)
    _field(embed, "Storage pool", pool or "unavailable")
    _field(embed, "Database", db_path)
    _field(embed, "VPS", f"{counts.get('running', 0)} running / {counts.get('total', 0)} total")
    return embed


def renew_embed(vps, new_expiration: str) -> discord.Embed:
    return discord.Embed(
        title=f"VPS #{vps.id} renewed",
        description=f"New expiration: {new_expiration[:19].replace('T', ' ')} UTC",
        color=OK,
    )
