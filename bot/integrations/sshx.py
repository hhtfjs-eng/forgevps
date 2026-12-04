"""SSHX browser terminal (https://sshx.io) integration.

The binary is fetched once per container (curl or wget), then reused.
A session is started with ``nohup`` and polled for its share URL for up
to ``URL_TIMEOUT`` seconds.  The sshx process is checked for liveness so
a dead process surfaces fast - with the real log output - instead of
burning the whole window and reporting a bare timeout.
"""
from __future__ import annotations

import asyncio
import logging
import re

log = logging.getLogger(__name__)

SSHX_BIN = "/usr/local/bin/sshx"
SSHX_LOG = "/var/log/sshx.log"
URL_TIMEOUT = 60.0  # generous window; sshx usually reports within 10-25s
POLL_INTERVAL = 1.0
_URL_RE = re.compile(r"https://sshx\.io/s#[A-Za-z0-9\-_]+")

# Base images that ship without curl or wget get a fetcher installed first.
_FETCHER_INSTALL = {
    "debian": (
        "export DEBIAN_FRONTEND=noninteractive; "
        "apt-get update -qq && apt-get install -y -qq curl"
    ),
    "alpine": "apk add --no-cache curl",
    "rhel": "(dnf install -y curl 2>/dev/null || yum install -y curl)",
    "suse": "zypper -n in curl",
}


class SSHXError(RuntimeError):
    pass


def _tail(text: str, limit: int = 300) -> str:
    """Single-line, truncated log tail for error messages."""
    cleaned = " ".join((text or "").split())
    return cleaned[:limit] if cleaned else "(log was empty)"


async def ensure_binary(backend, container_name: str, family: str = "debian") -> None:
    rc, _, _ = await backend.exec(
        container_name, f"test -x {SSHX_BIN}", timeout=10, check=False
    )
    if rc == 0:
        return
    # A fetcher is required to download the installer script.
    rc, _, _ = await backend.exec(
        container_name,
        "command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1",
        timeout=10,
        check=False,
    )
    if rc != 0:
        install = _FETCHER_INSTALL.get(family)
        if install is None:
            raise SSHXError(
                f"Neither curl nor wget is present in {container_name} and "
                f"OS family {family!r} has no automatic installer."
            )
        try:
            await backend.exec(container_name, install, timeout=300)
        except Exception as exc:
            raise SSHXError(
                f"Could not install a downloader (curl) inside the container: {exc}"
            ) from exc
    fetch = (
        'tmp="$(mktemp)"; rc=1; '
        "if command -v curl >/dev/null 2>&1; then "
        'curl -sSf https://sshx.io/get -o "$tmp" && rc=0; '
        "elif command -v wget >/dev/null 2>&1; then "
        'wget -qO "$tmp" https://sshx.io/get && rc=0; fi; '
        '[ "$rc" -eq 0 ] && sh "$tmp"; r2=$?; rm -f "$tmp"; exit $r2'
    )
    try:
        _, _, err = await backend.exec(container_name, fetch, timeout=300)
    except Exception as exc:
        raise SSHXError(f"sshx installer download failed: {_tail(str(exc))}") from exc
    rc, _, err2 = await backend.exec(
        container_name, f"test -x {SSHX_BIN}", timeout=10, check=False
    )
    if rc != 0:
        raise SSHXError(f"sshx binary install failed: {_tail(err or err2)}")


async def start_sshx(
    backend,
    container_name: str,
    family: str = "debian",
    url_timeout: float = URL_TIMEOUT,
    poll_interval: float = POLL_INTERVAL,
) -> str:
    """Start sshx in the container and return its real share URL."""
    await ensure_binary(backend, container_name, family)
    # Remove any stale log first: a previous session's URL must never be
    # mistaken for this session's URL.
    await backend.exec(
        container_name,
        f"pkill -x sshx >/dev/null 2>&1 || true; rm -f {SSHX_LOG}; "
        f"nohup {SSHX_BIN} > {SSHX_LOG} 2>&1 &",
        timeout=15,
        check=False,
    )
    loop = asyncio.get_running_loop()
    deadline = loop.time() + url_timeout
    last_log = ""
    while loop.time() < deadline:
        await asyncio.sleep(poll_interval)
        rc, out, _ = await backend.exec(
            container_name, f"cat {SSHX_LOG} 2>/dev/null", timeout=10, check=False
        )
        last_log = out or ""
        match = _URL_RE.search(last_log)
        if match:
            log.info("SSHX ready for %s", container_name)
            return match.group(0)
        # Fail fast when the process died without printing a URL.
        alive, _, _ = await backend.exec(
            container_name, "pgrep -x sshx >/dev/null 2>&1", timeout=10, check=False
        )
        if alive != 0:
            raise SSHXError(
                "SSHX exited without reporting a URL. Log: " + _tail(last_log)
            )
    raise SSHXError(
        f"SSHX did not report an access URL within {url_timeout:.0f} seconds "
        "(the container needs outbound access to sshx.io). Log tail: "
        + _tail(last_log)
    )


async def is_running(backend, container_name: str) -> bool:
    rc, _, _ = await backend.exec(
        container_name, "pgrep -x sshx >/dev/null 2>&1", timeout=10, check=False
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
        container_name, "pkill -x sshx >/dev/null 2>&1 || true",
        timeout=10, check=False,
    )
