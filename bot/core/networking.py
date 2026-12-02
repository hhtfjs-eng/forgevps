"""Public IP / network detection helpers."""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)


async def detect_public_ip(configured: str = "") -> str:
    """Return the configured public IP or best-effort detection.

    Order: explicit configuration wins, then the default-route source
    address, then a public echo service.  Returns '' when detection fails
    (callers must show 'unknown' rather than inventing an address).
    """
    if configured:
        return configured

    try:
        proc = await asyncio.create_subprocess_exec(
            "ip", "route", "get", "1.1.1.1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
        text = out.decode(errors="replace")
        for token in text.split():
            if token.startswith("src="):
                return token[4:]
        # Fallback parsing for "src <addr>" without the equals sign
        if " src " in text:
            return text.split(" src ", 1)[1].split()[0]
    except (OSError, asyncio.TimeoutError) as exc:
        log.debug("ip route detection failed: %s", exc)

    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            proc = await asyncio.create_subprocess_exec(
                "curl", "-sSf", "--max-time", "5", url,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=8)
            ip = out.decode(errors="replace").strip()
            if ip and ip.count(".") == 3:
                return ip
        except (OSError, asyncio.TimeoutError) as exc:
            log.debug("public IP echo failed for %s: %s", url, exc)

    return ""
