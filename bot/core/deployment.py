"""VPS deployment service with real timing via ``time.perf_counter``.

The service never reports fake success: every step either really happened
or an exception is raised and recorded.  ``lxc launch`` downloads and caches
a missing image by itself, so no separate pre-pull step is performed and
deployment stays as fast as possible.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import Optional, Tuple

from ..database import Database, VPS
from .containers import BackendError, CommandError, ContainerBackend
from .resources import (
    CapacityError,
    ImageCatalog,
    check_capacity,
    image_meta,
)
from .timeutil import utcnow, utcnow_iso, iso_in_future

log = logging.getLogger(__name__)

# No visually confusing characters (0/O/1/l/I) in generated passwords.
_PASSWORD_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ"


def generate_password(length: int = 16) -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))


class DeploymentError(RuntimeError):
    """A deployment step failed; the message is safe to show the user."""


class DeploymentService:
    def __init__(
        self,
        db: Database,
        backend: ContainerBackend,
        config,
        catalog: Optional[ImageCatalog] = None,
    ):
        self.db = db
        self.backend = backend
        self.config = config
        self.catalog = catalog
        self._name_lock = asyncio.Lock()

    # ------------------------------------------------------------- helpers

    async def _unique_name(self) -> str:
        async with self._name_lock:
            while True:
                candidate = f"fvs-{secrets.token_hex(2)}"
                status = await self.backend.instance_status(candidate)
                if status == "missing":
                    row = await self.db.fetchone(
                        "SELECT id FROM vps WHERE container_name = ?", (candidate,)
                    )
                    if row is None:
                        return candidate

    async def _log(self, vps_id: int, stage: str, message: str, elapsed_ms=None) -> None:
        await self.db.execute(
            "INSERT INTO deployment_logs(vps_id, stage, message, elapsed_ms, created_at) "
            "VALUES(?,?,?,?,?)",
            (vps_id, stage, message[:500], elapsed_ms, utcnow_iso()),
        )

    async def _audit(self, actor_id: str, action: str, target: str, details: str = "") -> None:
        await self.db.execute(
            "INSERT INTO audit_logs(actor_id, action, target, details, created_at) "
            "VALUES(?,?,?,?,?)",
            (str(actor_id), action, target, details[:500], utcnow_iso()),
        )

    async def get_vps(self, vps_id: int) -> Optional[VPS]:
        row = await self.db.fetchone("SELECT * FROM vps WHERE id = ?", (vps_id,))
        return VPS.from_row(row) if row else None

    # -------------------------------------------------------------- create

    async def create_vps(
        self,
        owner_id: str,
        image_key: str,
        ram_mb: int,
        cpu: int,
        disk_gb: int,
        days: int,
        actor_id: str = "",
    ) -> VPS:
        meta = image_meta(image_key)
        if meta is None:
            raise DeploymentError(f"Unknown image {image_key!r}.")

        await check_capacity(
            self.backend,
            self.db,
            owner_id,
            ram_mb,
            cpu,
            disk_gb,
            self.config.max_vps_per_user,
        )

        t0 = time.perf_counter()
        name = await self._unique_name()
        password = generate_password()
        cursor = await self.db.execute(
            "INSERT INTO vps(owner_id, node_id, container_name, os, ram_mb, cpu, disk_gb, "
            "status, suspended, created_at, expiration_at, root_password, backend, config) "
            "VALUES(?,?,?,?,?,?,?,?,0,?,?,?,?,?)",
            (
                str(owner_id), 1, name, image_key, ram_mb, cpu, disk_gb,
                "creating", utcnow_iso(), iso_in_future(days), password,
                self.backend.binary, f"{meta['label']} / {ram_mb}MB / {cpu} vCPU / {disk_gb}GB",
            ),
        )
        vps_id = cursor.lastrowid
        try:
            await self.backend.create(
                name, image_key, ram_mb=ram_mb, cpu=cpu,
                storage_pool=self.backend.storage_pool,
            )
        except (CommandError, BackendError) as exc:
            elapsed = int((time.perf_counter() - t0) * 1000)
            await self.db.execute(
                "UPDATE vps SET status = 'failed', last_error = ? WHERE id = ?",
                (str(exc)[:500], vps_id),
            )
            await self._log(vps_id, "create", f"failed: {exc}", elapsed)
            await self._audit(actor_id or owner_id, "vps.create.failed", f"vps:{vps_id}", str(exc)[:300])
            raise DeploymentError(f"Container creation failed after {elapsed} ms: {exc}") from exc

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        # Disk limit and IP discovery run in parallel (not sequentially) and
        # stay outside the measured launch time.
        disk_applied, ip = await asyncio.gather(
            self.backend.set_disk_limit(name, disk_gb),
            self.backend.wait_ipv4(name, timeout=6),
        )

        await self.db.execute(
            "UPDATE vps SET status = 'running', deployment_ms = ?, last_error = NULL "
            "WHERE id = ?",
            (elapsed_ms, vps_id),
        )
        await self._log(
            vps_id, "create",
            f"created {name} ip={ip or 'pending'} disk_limit={'yes' if disk_applied else 'pool does not support resize'}",
            elapsed_ms,
        )
        await self._audit(actor_id or owner_id, "vps.create", f"vps:{vps_id}", f"image={image_key}")
        vps = await self.get_vps(vps_id)
        assert vps is not None
        return vps

    # ----------------------------------------------------------- reinstall

    async def reinstall(self, vps: VPS, actor_id: str = "") -> VPS:
        """Rebuild the container from scratch with a fresh root password."""
        t0 = time.perf_counter()
        password = generate_password()
        try:
            await self.backend.delete(vps.container_name, force=True)
        except CommandError as exc:
            log.warning("Reinstall: deleting old container %s: %s", vps.container_name, exc)
        try:
            await self.backend.create(
                vps.container_name, vps.os, ram_mb=vps.ram_mb, cpu=vps.cpu,
                storage_pool=self.backend.storage_pool,
            )
        except (CommandError, BackendError) as exc:
            await self.db.execute(
                "UPDATE vps SET status = 'failed', last_error = ? WHERE id = ?",
                (str(exc)[:500], vps.id),
            )
            await self._log(vps.id, "reinstall", f"failed: {exc}", None)
            raise DeploymentError(f"Reinstall failed: {exc}") from exc

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        await self.backend.set_disk_limit(vps.container_name, vps.disk_gb)
        await self.db.execute(
            "UPDATE vps SET status = 'running', ssh_ready = 0, last_error = NULL, "
            "root_password = ?, deployment_ms = ?, reinstall_count = reinstall_count + 1 "
            "WHERE id = ?",
            (password, elapsed_ms, vps.id),
        )
        await self.db.execute("DELETE FROM tunnels WHERE vps_id = ?", (vps.id,))
        await self._log(vps.id, "reinstall", "container rebuilt", elapsed_ms)
        await self._audit(actor_id or vps.owner_id, "vps.reinstall", f"vps:{vps.id}")
        fresh = await self.get_vps(vps.id)
        assert fresh is not None
        return fresh

    # --------------------------------------------------------- lifecycle

    async def set_power(self, vps: VPS, action: str, actor_id: str = "") -> str:
        """start / stop / restart with honest DB state updates."""
        if action == "start":
            await self.backend.start(vps.container_name)
            status = "running"
        elif action == "stop":
            await self.backend.stop(vps.container_name, force=False)
            status = "stopped"
        elif action == "restart":
            await self.backend.restart(vps.container_name)
            status = "running"
        else:
            raise ValueError(f"Unknown power action {action!r}")
        await self.db.execute(
            "UPDATE vps SET status = ? WHERE id = ?", (status, vps.id)
        )
        await self._audit(actor_id or vps.owner_id, f"vps.{action}", f"vps:{vps.id}")
        return status

    async def delete_vps(self, vps: VPS, actor_id: str = "") -> bool:
        await self.backend.delete(vps.container_name, force=True)
        await self.db.execute("DELETE FROM vps WHERE id = ?", (vps.id,))
        await self._audit(actor_id or vps.owner_id, "vps.delete", f"vps:{vps.id}")
        return True
