"""Expiration and purge background service."""
from __future__ import annotations

import asyncio
import logging

from .timeutil import iso_in_past, is_past, parse_iso, utcnow, utcnow_iso

log = logging.getLogger(__name__)


class ExpirationService:
    """Suspends expired VPS and purges them after a grace period."""

    interval_seconds = 300

    def __init__(self, bot):
        self.bot = bot

    async def run(self) -> None:
        log.info("Expiration service started (interval %ss)", self.interval_seconds)
        while True:
            try:
                suspended = await self.scan_once()
                purged = await self.purge_once()
                if suspended or purged:
                    log.info("Expiration tick: suspended=%s purged=%s", len(suspended), len(purged))
            except asyncio.CancelledError:
                raise
            except Exception:  # keep the loop alive; log the real error
                log.exception("Expiration tick failed")
            await asyncio.sleep(self.interval_seconds)

    async def scan_once(self):
        """Suspend every VPS past its expiration time. Returns affected ids."""
        db = self.bot.db
        rows = await db.fetchall(
            "SELECT * FROM vps WHERE suspended = 0 AND expiration_at IS NOT NULL "
            "AND status != 'creating'"
        )
        suspended: list = []
        for row in rows:
            if not is_past(row["expiration_at"]):
                continue
            from ..database.models import VPS  # local import to avoid cycles

            vps = VPS.from_row(row)
            try:
                if await self.bot.backend.instance_status(vps.container_name) != "missing":
                    await self.bot.backend.stop(vps.container_name, force=True)
            except Exception as exc:
                log.error("Cannot stop expired container %s: %s", vps.container_name, exc)
            await db.execute(
                "UPDATE vps SET suspended = 1, status = 'stopped', "
                "last_error = 'expired' WHERE id = ?",
                (vps.id,),
            )
            await db.execute(
                "INSERT INTO audit_logs(actor_id, action, target, details, created_at) "
                "VALUES(?,?,?,?,?)",
                ("system", "vps.expire", f"vps:{vps.id}", "auto-suspended", utcnow_iso()),
            )
            suspended.append(vps.id)
            await self._notify(vps, "expired")
        return suspended

    async def purge_once(self):
        """Delete VPS that expired more than ``purge_after_days`` ago."""
        purge_days = getattr(self.bot.config, "purge_after_days", 3)
        if purge_days <= 0:
            return []
        db = self.bot.db
        rows = await db.fetchall("SELECT * FROM vps WHERE suspended = 1")
        purged: list = []
        cutoff = iso_in_past(purge_days)
        for row in rows:
            expiration = row.get("expiration_at")
            if not expiration:
                continue
            try:
                if parse_iso(expiration) > utcnow().replace(microsecond=0):
                    continue
            except (TypeError, ValueError):
                continue
            if parse_iso(expiration) > parse_iso(cutoff):
                continue
            from ..database.models import VPS

            vps = VPS.from_row(row)
            try:
                await self.bot.backend.delete(vps.container_name, force=True)
            except Exception as exc:
                log.warning("Purge: container %s already gone (%s)", vps.container_name, exc)
            await db.execute("DELETE FROM vps WHERE id = ?", (vps.id,))
            await db.execute(
                "INSERT INTO audit_logs(actor_id, action, target, details, created_at) "
                "VALUES(?,?,?,?,?)",
                ("system", "vps.purge", f"vps:{vps.id}", "auto-purged", utcnow_iso()),
            )
            purged.append(vps.id)
            await self._notify(vps, "purged")
        return purged

    async def _notify(self, vps, kind: str) -> None:
        """Best-effort DM to the owner; never raises."""
        try:
            user = await self.bot.fetch_user(int(vps.owner_id))
            if user is not None:
                action = "suspended" if kind == "expired" else "deleted from the node"
                await user.send(
                    f"Your VPS **#{vps.id}** (`{vps.container_name}`) was {action} "
                    f"because it {('reached its expiration time' if kind == 'expired' else 'was past the purge grace period')}."
                )
        except Exception:
            pass
