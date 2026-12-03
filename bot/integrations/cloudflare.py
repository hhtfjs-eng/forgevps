"""Optional Cloudflare tunnel support (quick tunnels or named tokens)."""
from __future__ import annotations

import asyncio
import logging
import re

log = logging.getLogger(__name__)

CF_BIN = "/usr/local/bin/cloudflared"
CF_LOG = "/var/log/cloudflared.log"
_QUICK_URL_RE = re.compile(r"https://[A-Za-z0-9\-]+\.trycloudflare\.com")


class CloudflareError(RuntimeError):
    pass


async def _detect_arch(backend, container_name: str) -> str:
    rc, out, _ = await backend.exec(
        container_name, "uname -m", timeout=10, check=False
    )
    machine = out.strip() if rc == 0 else ""
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    raise CloudflareError(f"Unsupported architecture for cloudflared: {machine or 'unknown'}")


async def _ensure_binary(backend, container_name: str) -> None:
    rc, _, _ = await backend.exec(
        container_name, f"test -x {CF_BIN}", timeout=10, check=False
    )
    if rc == 0:
        return
    arch = await _detect_arch(backend, container_name)
    await backend.exec(
        container_name,
        f"curl -sSfL https://github.com/cloudflare/cloudflared/releases/latest/download/"
        f"cloudflared-linux-{arch} -o {CF_BIN} && chmod +x {CF_BIN}",
        timeout=300,
    )


async def start_quick_tunnel(backend, container_name: str) -> str:
    """Start a trycloudflare quick tunnel for TCP/22 and return its real URL."""
    try:
        await _ensure_binary(backend, container_name)
    except Exception as exc:
        raise CloudflareError(f"cloudflared install failed: {exc}") from exc

    await backend.exec(
        container_name,
        f"pkill -f cloudflared >/dev/null 2>&1; rm -f {CF_LOG}; "
        f"nohup {CF_BIN} tunnel --no-autoupdate --url tcp://localhost:22 "
        f"> {CF_LOG} 2>&1 &",
        timeout=15,
        check=False,
    )
    for _ in range(30):
        await asyncio.sleep(1)
        rc, out, _ = await backend.exec(
            container_name, f"cat {CF_LOG} 2>/dev/null", timeout=10, check=False
        )
        match = _QUICK_URL_RE.search(out)
        if match:
            log.info("Cloudflare quick tunnel for %s: %s", container_name, match.group(0))
            return match.group(0)
    raise CloudflareError("Cloudflare quick tunnel did not report a URL within 30 seconds.")


async def start_token_tunnel(backend, container_name: str, token: str) -> bool:
    """Run a named tunnel with the provided token. Returns True when the
    process is alive; no URL is fabricated (named tunnels have fixed names)."""
    try:
        await _ensure_binary(backend, container_name)
    except Exception as exc:
        raise CloudflareError(f"cloudflared install failed: {exc}") from exc
    await backend.exec(
        container_name,
        f"pkill -f cloudflared >/dev/null 2>&1; "
        f"nohup {CF_BIN} tunnel --no-autoupdate run --token {token} "
        f"> {CF_LOG} 2>&1 &",
        timeout=15,
        check=False,
    )
    await asyncio.sleep(3)
    rc, _, _ = await backend.exec(
        container_name, "pgrep -f cloudflared >/dev/null 2>&1", timeout=10, check=False
    )
    return rc == 0
