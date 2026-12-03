"""AI health agent: periodic probing plus cooldown-based self-repair.

Every check records real findings in the ``health_checks`` table.  Repair
actions are rate limited per VPS via the configured cooldown so a flapping
service cannot trigger an infinite restart loop.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List

from ..core.resources import family_for
from ..core.timeutil import utcnow_iso
from . import pinggy, ssh, sshx

log = logging.getLogger(__name__)


class AIHealthAgent:
    def __init__(self, db, backend, config):
        self.db = db
        self.backend = backend
        self.config = config
        self._cooldown: Dict[int, float] = {}

    # ------------------------------------------------------------- main loop

    async def run(self) -> None:
        log.info(
            "AI health agent started (interval=%ss cooldown=%ss)",
            self.config.ai_interval, self.config.ai_cooldown,
        )
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("AI health tick failed")
            await asyncio.sleep(self.config.ai_interval)

    async def tick(self) -> None:
        rows = await self.db.fetchall(
            "SELECT * FROM vps WHERE status = 'running' AND suspended = 0"
        )
        for row in rows:
            from ..database.models import VPS

            vps = VPS.from_row(row)
            try:
                await self.check_and_repair(vps)
            except Exception as exc:
                log.error("Health check for vps %s failed: %s", vps.id, exc)

    # -------------------------------------------------------------- checks

    async def collect(self, vps) -> List[str]:
        """Return a list of issue codes observed right now."""
        issues: List[str] = []
        status = await self.backend.instance_status(vps.container_name)
        if status.lower() != "running":
            issues.append("container_down")
        if vps.ssh_ready:
            rc, _, _ = await self.backend.exec(
                vps.container_name,
                "pgrep -x sshd >/dev/null 2>&1 || pgrep -f 'sshd' >/dev/null 2>&1",
                timeout=10, check=False,
            )
            if rc != 0:
                issues.append("sshd_down")
        rows = await self.db.fetchall(
            "SELECT kind FROM tunnels WHERE vps_id = ? AND status = 'active'", (vps.id,)
        )
        kinds = {r["kind"] for r in rows}
        if "pinggy" in kinds:
            if not await pinggy.is_running(self.backend, vps.container_name):
                issues.append("pinggy_down")
        if "sshx" in kinds:
            if not await sshx.is_running(self.backend, vps.container_name):
                issues.append("sshx_down")
        return issues

    async def check_and_repair(self, vps) -> str:
        issues = await self.collect(vps)
        if not issues:
            await self._record(vps.id, "ok", "", "")
            return "ok"

        now = time.monotonic()
        last = self._cooldown.get(vps.id, 0.0)
        if now - last < self.config.ai_cooldown:
            await self._record(vps.id, "degraded", ",".join(issues), "cooldown active, no repair")
            return "degraded (cooldown)"

        self._cooldown[vps.id] = now
        actions: List[str] = []
        family = family_for(vps.os)

        if "container_down" in issues:
            try:
                await self.backend.start(vps.container_name)
                actions.append("started container")
            except Exception as exc:
                actions.append(f"start failed: {str(exc)[:120]}")

        if "sshd_down" in issues:
            try:
                ok = await ssh.restart_sshd(self.backend, vps.container_name, family)
                actions.append("restarted sshd" if ok else "sshd restart did not verify")
            except Exception as exc:
                actions.append(f"sshd restart failed: {str(exc)[:120]}")

        if "pinggy_down" in issues:
            try:
                host, port = await pinggy.start_pinggy(self.backend, vps.container_name, family)
                await self._upsert_tunnel(vps.id, "pinggy",
                                          url=f"tcp://{host}:{port}", host=host, port=port)
                actions.append(f"restarted pinggy {host}:{port}")
            except Exception as exc:
                actions.append(f"pinggy restart failed: {str(exc)[:120]}")

        if "sshx_down" in issues:
            try:
                url = await sshx.start_sshx(self.backend, vps.container_name)
                await self._upsert_tunnel(vps.id, "sshx", url=url)
                actions.append("restarted sshx")
            except Exception as exc:
                actions.append(f"sshx restart failed: {str(exc)[:120]}")

        remaining = await self.collect(vps)
        status = "ok" if not remaining else "failed"
        await self._record(vps.id, status, ",".join(remaining), "; ".join(actions))
        return status

    async def probe_now(self, vps) -> Dict[str, object]:
        """On-demand check for commands. Returns a plain summary dict."""
        issues = await self.collect(vps)
        status = "ok" if not issues else "degraded"
        await self._record(vps.id, status, ",".join(issues), "manual probe")
        return {"status": status, "issues": issues}

    # ------------------------------------------------------------- helpers

    async def _record(self, vps_id: int, status: str, details: str, actions: str) -> None:
        await self.db.execute(
            "INSERT INTO health_checks(vps_id, status, details, actions, created_at) "
            "VALUES(?,?,?,?,?)",
            (vps_id, status, details[:500], actions[:500], utcnow_iso()),
        )

    async def _upsert_tunnel(self, vps_id: int, kind: str, url: str = "",
                             host: str = "", port=None) -> None:
        now = utcnow_iso()
        existing = await self.db.fetchone(
            "SELECT id FROM tunnels WHERE vps_id = ? AND kind = ?", (vps_id, kind)
        )
        if existing:
            await self.db.execute(
                "UPDATE tunnels SET url = ?, host = ?, port = ?, status = 'active', "
                "updated_at = ? WHERE id = ?",
                (url, host, port, now, existing["id"]),
            )
        else:
            await self.db.execute(
                "INSERT INTO tunnels(vps_id, kind, url, host, port, status, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (vps_id, kind, url, host, port, "active", now, now),
            )
