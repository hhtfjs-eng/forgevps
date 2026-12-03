"""Post-deployment provisioning orchestration (SSH + tunnels).

Runs as a background task after a container is created or reinstalled so
that the visible create latency stays below 5 seconds.  Every step records
its honest result in the database; nothing is marked ready without proof.
"""
from __future__ import annotations

import logging
from typing import Dict

from . import cloudflare, pinggy, ssh, sshx
from .cloudflare import CloudflareError
from ..core.resources import family_for
from ..core.timeutil import utcnow_iso

log = logging.getLogger(__name__)


async def _record_tunnel(bot, vps_id: int, kind: str, status: str,
                         url: str = "", host: str = "", port=None) -> None:
    now = utcnow_iso()
    existing = await bot.db.fetchone(
        "SELECT id FROM tunnels WHERE vps_id = ? AND kind = ?", (vps_id, kind)
    )
    if existing:
        await bot.db.execute(
            "UPDATE tunnels SET url = ?, host = ?, port = ?, status = ?, updated_at = ? "
            "WHERE id = ?",
            (url, host, port, status, now, existing["id"]),
        )
    else:
        await bot.db.execute(
            "INSERT INTO tunnels(vps_id, kind, url, host, port, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (vps_id, kind, url, host, port, status, now, now),
        )


async def provision_vps(bot, vps) -> Dict[str, object]:
    """SSH setup + tunnels. Returns a summary dict with honest results."""
    db = bot.db
    backend = bot.backend
    config = bot.config
    summary: Dict[str, object] = {
        "ssh_ok": False,
        "ssh_error": "",
        "pinggy": None,
        "pinggy_error": "",
        "sshx": None,
        "sshx_error": "",
        "cloudflare": None,
        "cloudflare_error": "",
    }

    # 1. SSH (OS-specialised)
    family = family_for(vps.os)
    try:
        await ssh.provision_ssh(backend, vps.container_name, family, vps.root_password or "")
        await db.execute("UPDATE vps SET ssh_ready = 1, last_error = NULL WHERE id = ?", (vps.id,))
        summary["ssh_ok"] = True
    except Exception as exc:
        error = str(exc)[:400]
        await db.execute("UPDATE vps SET last_error = ? WHERE id = ?", (error, vps.id))
        summary["ssh_error"] = error
        log.error("SSH provisioning failed for %s: %s", vps.container_name, exc)

    # 2. Tunnels (non-blocking; failures recorded, never fabricated)
    if config.tunnel_enabled:
        try:
            host, port = await pinggy.start_pinggy(backend, vps.container_name, family)
            await _record_tunnel(bot, vps.id, "pinggy", "active",
                                 url=f"tcp://{host}:{port}", host=host, port=port)
            summary["pinggy"] = {"host": host, "port": port}
        except Exception as exc:
            summary["pinggy_error"] = str(exc)[:400]
            await _record_tunnel(bot, vps.id, "pinggy", "failed")
            log.error("Pinggy failed for %s: %s", vps.container_name, exc)

        try:
            url = await sshx.start_sshx(backend, vps.container_name)
            await _record_tunnel(bot, vps.id, "sshx", "active", url=url)
            summary["sshx"] = url
        except Exception as exc:
            summary["sshx_error"] = str(exc)[:400]
            await _record_tunnel(bot, vps.id, "sshx", "failed")
            log.error("SSHX failed for %s: %s", vps.container_name, exc)

        if config.cloudflare_quick or config.cloudflare_token:
            try:
                if config.cloudflare_token:
                    ok = await cloudflare.start_token_tunnel(
                        backend, vps.container_name, config.cloudflare_token
                    )
                    if ok:
                        await _record_tunnel(bot, vps.id, "cloudflare", "active")
                        summary["cloudflare"] = "named tunnel active"
                    else:
                        raise CloudflareError("cloudflared process is not running")
                else:
                    url = await cloudflare.start_quick_tunnel(backend, vps.container_name)
                    await _record_tunnel(bot, vps.id, "cloudflare", "active", url=url)
                    summary["cloudflare"] = url
            except Exception as exc:
                summary["cloudflare_error"] = str(exc)[:400]
                await _record_tunnel(bot, vps.id, "cloudflare", "failed")
                log.error("Cloudflare failed for %s: %s", vps.container_name, exc)

    return summary
