"""SSHX browser terminal (https://sshx.io) integration."""
from __future__ import annotations

import asyncio
import logging
import re

log = logging.getLogger(__name__)

SSHX_BIN = "/usr/local/bin/sshx"
SSHX_LOG = "/var/log/sshx.log"
_URL_RE = re.compile(r"https://sshx\.io/s#[A-Za-z0-9\-_]+")


class SSHXError(RuntimeError):
    pass


async def ensure_binary(backend, container_name: str) -> None:
    rc, _, _ = await backend.exec(
        container_name, f"test -x {SSHX_BIN}", timeout=10, check=False
    )
    if rc == 0:
        return
    await backend.exec(
        container_name, "curl -sSf https://sshx.io/get | sh", timeout=180
    )
    rc, _, err = await backend.exec(
        container_name, f"test -x {SSHX_BIN}", timeout=10, check=False
    )
    if rc != 0:
        raise SSHXError(f"sshx binary install failed: {err.strip()[:200]}")


async def start_sshx(backend, container_name: str) -> str:
    """Start sshx in the container and return its real share URL."""
    await ensure_binary(backend, container_name)
    await backend.exec(
        container_name,
        f"pkill -f {SSHX_BIN} >/dev/null 2>&1; "
        f"nohup {SSHX_BIN} > {SSHX_LOG} 2>&1 &",
        timeout=15,
        check=False,
    )
    for _ in range(20):
        await asyncio.sleep(1)
        rc, out, _ = await backend.exec(
            container_name, f"cat {SSHX_LOG} 2>/dev/null", timeout=10, check=False
        )
        match = _URL_RE.search(out)
        if match:
            log.info("SSHX ready for %s", container_name)
            return match.group(0)
    raise SSHXError("SSHX did not report an access URL within 20 seconds.")


async def is_running(backend, container_name: str) -> bool:
    rc, _, _ = await backend.exec(
        container_name, "pgrep -f sshx >/dev/null 2>&1", timeout=10, check=False
    )
    return rc == 0


async def get_url(backend, container_name: str) -> str:
    """Return the URL from a running instance's log, '' when absent."""
    rc, out, _ = await backend.exec(
        container_name, f"cat {SSHX_LOG} 2>/dev/null", timeout=10, check=False
    )
    match = _URL_RE.search(out) if rc == 0 else None
    return match.group(0) if match else ""


async def stop_sshx(backend, container_name: str) -> None:
    await backend.exec(
        container_name, f"pkill -f {SSHX_BIN} >/dev/null 2>&1 || true",
        timeout=10, check=False,
    )
