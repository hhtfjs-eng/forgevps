"""Supported OS images, verification catalog and capacity checks.

Only images whose existence is verified against the backend (cached locally
or present on their remote) are shown to users.  All images are verified in
parallel, so the catalog is ready in a couple of seconds.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, Optional, Set

from .containers import ContainerBackend, CommandError, GIB, MIB

log = logging.getLogger(__name__)

# key -> remote reference on the community image server
SUPPORTED_IMAGES: Dict[str, Dict[str, str]] = {
    "ubuntu20":   {"ref": "images:ubuntu/20.04",    "label": "Ubuntu 20.04 LTS",  "family": "debian"},
    "ubuntu22":   {"ref": "images:ubuntu/22.04",    "label": "Ubuntu 22.04 LTS",  "family": "debian"},
    "ubuntu24":   {"ref": "images:ubuntu/24.04",    "label": "Ubuntu 24.04 LTS",  "family": "debian"},
    "ubuntu25":   {"ref": "images:ubuntu/25.10",    "label": "Ubuntu 25.10",      "family": "debian"},
    "ubuntu26":   {"ref": "images:ubuntu/26.04",    "label": "Ubuntu 26.04",      "family": "debian"},
    "debian11":   {"ref": "images:debian/11",       "label": "Debian 11",         "family": "debian"},
    "debian12":   {"ref": "images:debian/12",       "label": "Debian 12",         "family": "debian"},
    "debian13":   {"ref": "images:debian/13",       "label": "Debian 13",         "family": "debian"},
    "alpine320":  {"ref": "images:alpine/3.20",     "label": "Alpine 3.20",       "family": "alpine"},
    "alpine321":  {"ref": "images:alpine/3.21",     "label": "Alpine 3.21",       "family": "alpine"},
    "rocky9":     {"ref": "images:rockylinux/9",    "label": "Rocky Linux 9",     "family": "rhel"},
    "alma9":      {"ref": "images:almalinux/9",     "label": "AlmaLinux 9",       "family": "rhel"},
    "opensuse15": {"ref": "images:opensuse/15.6",   "label": "openSUSE 15.6",     "family": "suse"},
    "centos9":    {"ref": "images:centos/9-Stream", "label": "CentOS Stream 9",   "family": "rhel"},
}

DEFAULT_IMAGE = "ubuntu24"

# Hard limits per VPS (validated again in commands)
MIN_RAM_MB, MAX_RAM_MB = 256, 16384
MIN_CPU, MAX_CPU = 1, 8
MIN_DISK_GB, MAX_DISK_GB = 5, 200
MAX_DAYS = 365


def image_meta(key: str) -> Optional[Dict[str, str]]:
    return SUPPORTED_IMAGES.get(str(key).strip().lower())


def family_for(image_key: str) -> str:
    meta = image_meta(image_key)
    return meta["family"] if meta else "debian"


class ImageCatalog:
    """Verifies which OS images are actually usable on this node."""

    def __init__(self, backend: ContainerBackend):
        self.backend = backend
        self._available: Set[str] = set()
        self.refreshed_at: Optional[str] = None
        self._refreshing: bool = False

    async def refresh(self) -> Set[str]:
        if self._refreshing:
            return set(self._available)
        self._refreshing = True
        try:
            cached = await self.backend.cached_images()

            async def _verify(key: str, meta: Dict[str, str]) -> Optional[str]:
                # cached locally (fast path) or verified on the remote server
                aliases = {key, meta["ref"], meta["ref"].split(":", 1)[1]}
                if aliases & cached:
                    return key
                if await self.backend.image_available(meta["ref"]):
                    return key
                return None

            # All images are verified concurrently: one image takes as long
            # as the slowest probe instead of the sum of all probes.
            results = await asyncio.gather(
                *(_verify(key, meta) for key, meta in SUPPORTED_IMAGES.items()),
                return_exceptions=True,
            )
            available = {r for r in results if isinstance(r, str)}
            self._available = available
            self.refreshed_at = datetime.now(timezone.utc).isoformat()
            log.info("Image catalog refreshed: %s", ", ".join(sorted(available)) or "none")
            return set(available)
        finally:
            self._refreshing = False

    def available(self) -> Set[str]:
        return set(self._available)

    def is_available(self, key: str) -> bool:
        return key in self._available

    async def ensure_cached(self, key: str) -> bool:
        """Pull the image into the local cache if it is not cached yet."""
        meta = image_meta(key)
        if meta is None:
            return False
        cached = await self.backend.cached_images()
        if key in cached or meta["ref"] in cached:
            return True
        await self.backend.pull_image(meta["ref"], key)
        return True


class CapacityError(RuntimeError):
    """Raised when the host cannot honour a new VPS specification."""


def host_memory() -> Dict[str, int]:
    """Real host memory numbers from /proc/meminfo (bot runs on the host)."""
    values: Dict[str, int] = {"total": 0, "available": 0}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if not parts:
                    continue
                key = parts[0].rstrip(":")
                if key in values and len(parts) >= 2:
                    values[key] = int(parts[1]) * 1024  # kB -> bytes
    except OSError as exc:
        raise CapacityError(f"Cannot read /proc/meminfo: {exc}") from exc
    return values


async def check_capacity(
    backend: ContainerBackend,
    db,
    owner_id: str,
    ram_mb: int,
    cpu: int,
    disk_gb: int,
    max_per_user: int,
) -> None:
    """Refuse to create a VPS the host cannot actually support."""
    mem = host_memory()
    needed = ram_mb * MIB
    if mem["available"] and mem["available"] < needed:
        raise CapacityError(
            f"Host has only {mem['available'] // MIB} MB RAM available, "
            f"but {ram_mb} MB was requested."
        )

    rows = await db.fetchall("SELECT ram_mb, status, suspended FROM vps")
    allocated = sum(
        int(r["ram_mb"]) * MIB
        for r in rows
        if r["status"] == "running" and not r["suspended"]
    )
    if mem["total"] and allocated + needed > mem["total"]:
        raise CapacityError(
            "Allocated RAM of running VPS plus this request would exceed the "
            "host physical RAM. Reduce the request or free resources."
        )

    pool = backend.storage_pool
    if pool:
        res = await backend.storage_resources(pool)
        if res.get("total") is not None and res.get("used") is not None:
            free_bytes = res["total"] - res["used"]
            if free_bytes < disk_gb * GIB:
                raise CapacityError(
                    f"Storage pool {pool!r} has only {free_bytes // GIB} GB free, "
                    f"but {disk_gb} GB was requested."
                )

    row = await db.fetchone(
        "SELECT COUNT(*) AS n FROM vps WHERE owner_id = ?", (str(owner_id),)
    )
    if row and int(row["n"]) >= max_per_user:
        raise CapacityError(
            f"You already own {row['n']} VPS (limit {max_per_user}). "
            "Delete one first or ask an admin."
        )


async def host_load() -> Dict[str, object]:
    """Real load average and core count for the node view."""
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as fh:
            parts = fh.read().split()
        load1, load5, load15 = parts[0], parts[1], parts[2]
    except (OSError, IndexError):
        load1 = load5 = load15 = "?"
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as fh:
            cores = sum(1 for line in fh if line.startswith("processor"))
    except OSError:
        cores = 0
    return {"load1": load1, "load5": load5, "load15": load15, "cores": cores}
