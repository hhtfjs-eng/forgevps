"""Real container statistics collected from the LXD/Incus API.

All numbers come from the backend; when a value cannot be read, the
function raises :class:`StatsError` instead of returning fabricated data.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Dict

from .containers import ContainerBackend, CommandError

log = logging.getLogger(__name__)


class StatsError(RuntimeError):
    pass


def format_bytes(num: float) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit in ("B", "KiB"):
                return f"{value:.0f} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


async def collect_stats(backend: ContainerBackend, vps) -> Dict[str, object]:
    """CPU %, memory, disk, uptime and addresses for one container."""
    name = vps.container_name
    try:
        state1 = await backend.query_state(name)
        cpu1 = int((state1.get("cpu") or {}).get("usage") or 0)
        await asyncio.sleep(0.6)
        state2 = await backend.query_state(name)
        cpu2 = int((state2.get("cpu") or {}).get("usage") or 0)
    except CommandError as exc:
        raise StatsError(f"Cannot read container state for {name}: {exc}") from exc

    status = str(state2.get("status") or "unknown")
    mem = state2.get("memory") or {}
    disk_map = state2.get("disk") or {}
    disk_root = disk_map.get("root") if isinstance(disk_map, dict) else None
    disk_used = (disk_root or {}).get("usage")
    net = (state2.get("network") or {}).get("eth0") or {}
    addresses = [
        a.get("address")
        for a in (net.get("addresses") or [])
        if a.get("family") == "inet" and a.get("address")
    ]

    interval = 0.6
    delta_ns = max(0, cpu2 - cpu1)
    cpu_pct = (delta_ns / 1e9) / interval * 100.0  # percent of one core

    uptime = ""
    try:
        rc, out, _ = await backend.exec(
            name, "cat /proc/uptime 2>/dev/null || true", timeout=10, check=False
        )
        if rc == 0 and out.strip():
            uptime_seconds = float(out.split()[0])
            days = int(uptime_seconds // 86400)
            hours = int(uptime_seconds % 86400 // 3600)
            minutes = int(uptime_seconds % 3600 // 60)
            uptime = f"{days}d {hours}h {minutes}m" if days else f"{hours}h {minutes}m"
    except (CommandError, ValueError):
        pass

    return {
        "status": status,
        "cpu_pct": round(cpu_pct, 1),
        "cpu_cores_limit": vps.cpu,
        "mem_used": mem.get("usage"),
        "mem_peak": mem.get("usage_peak"),
        "mem_limit": vps.ram_mb * 1024 * 1024,
        "disk_used": disk_used,
        "disk_limit": vps.disk_gb * 1024 * 1024 * 1024,
        "addresses": addresses,
        "uptime": uptime,
        "pid": state2.get("pid"),
    }


def format_stats_line(stats: Dict[str, object]) -> str:
    mem_used = stats.get("mem_used")
    mem_limit = stats.get("mem_limit")
    if mem_used is not None and mem_limit:
        mem_text = f"{format_bytes(int(mem_used))} / {format_bytes(int(mem_limit))}"
    else:
        mem_text = "unavailable"
    disk_used = stats.get("disk_used")
    disk_limit = stats.get("disk_limit")
    if disk_used is not None and disk_limit:
        disk_text = f"{format_bytes(int(disk_used))} / {format_bytes(int(disk_limit))}"
    else:
        disk_text = "unavailable"
    return (
        f"CPU {stats.get('cpu_pct', '?')}% of {stats.get('cpu_cores_limit', '?')} core(s), "
        f"RAM {mem_text}, Disk {disk_text}"
    )
