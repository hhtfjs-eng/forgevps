"""Pinggy TCP tunnels: expose container SSH on a real public host/port."""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Tuple

log = logging.getLogger(__name__)

_TUNNEL_RE = re.compile(r"tcp://([A-Za-z0-9.\-]+\.a\.pinggy\.io):(\d+)")
PINGGY_LOG = "/var/log/pinggy.log"


class PinggyError(RuntimeError):
    pass


async def ensure_client(backend, container_name: str, family: str) -> None:
    install = {
        "debian": "apt-get install -y -qq openssh-client",
        "alpine": "apk add --no-cache openssh-client",
        "rhel": "(dnf install -y openssh-clients 2>/dev/null || yum install -y openssh-clients)",
        "suse": "zypper -n in openssh",
    }.get(family)
    if not install:
        raise PinggyError(f"Unsupported OS family {family!r} for Pinggy.")
    rc, _, _ = await backend.exec(
        container_name, "command -v ssh >/dev/null 2>&1", timeout=10, check=False
    )
    if rc != 0:
        await backend.exec(container_name, install, timeout=300)


async def start_pinggy(
    backend, container_name: str, family: str
) -> Tuple[str, int]:
    """Start the tunnel and return the real (host, port) assigned by Pinggy."""
    await ensure_client(backend, container_name, family)
    cmd = (
        "pkill -f 'a.pinggy.io' >/dev/null 2>&1; "
        f"rm -f {PINGGY_LOG}; "
        "nohup ssh -p 443 "
        "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
        "-o ServerAliveInterval=30 -o ServerAliveCountMax=3 "
        "-o ExitOnForwardFailure=yes "
        "-R0:0.0.0.0:22 tcp@a.pinggy.io "
        f"> {PINGGY_LOG} 2>&1 &"
    )
    await backend.exec(container_name, cmd, timeout=15, check=False)

    for _ in range(30):
        await asyncio.sleep(1)
        rc, out, _ = await backend.exec(
            container_name, f"cat {PINGGY_LOG} 2>/dev/null", timeout=10, check=False
        )
        match = _TUNNEL_RE.search(out)
        if match:
            host, port = match.group(1), int(match.group(2))
            log.info("Pinggy tunnel for %s: %s:%s", container_name, host, port)
            return host, port
    raise PinggyError(
        "Pinggy did not report a tunnel address within 30 seconds. "
        "Check the container's internet access or try again later."
    )


async def is_running(backend, container_name: str) -> bool:
    rc, _, _ = await backend.exec(
        container_name, "pgrep -f 'a.pinggy.io' >/dev/null 2>&1",
        timeout=10, check=False,
    )
    return rc == 0


async def stop_pinggy(backend, container_name: str) -> None:
    await backend.exec(
        container_name, "pkill -f 'a.pinggy.io' >/dev/null 2>&1 || true",
        timeout=10, check=False,
    )
