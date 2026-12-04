"""SSHX integration tests with a fake backend (no real containers needed).

Covers the failures seen in production: slow URL reporting (20s window was
too short), a dead sshx process, stale-log confusion and missing fetchers.
"""
from __future__ import annotations

import pytest

from bot.core.containers import CommandError
from bot.integrations import sshx

URL = "https://sshx.io/s#abcdef123456"


class FakeSSHXBackend:
    """Simulates a container's exec surface for sshx flows."""

    def __init__(self, url_after=None, die_at=None, session_log="", stale_log="",
                 has_binary=False, has_fetcher=True, fetcher_installable=True):
        self.url_after = url_after      # poll count when the URL appears
        self.die_at = die_at            # poll count when the process dies
        self.session_log = session_log  # content the fresh sshx writes
        self.stale_log = stale_log      # leftover file content before start
        self.has_binary = has_binary
        self.has_fetcher = has_fetcher
        self.fetcher_installable = fetcher_installable
        self.polls = 0
        self.installed = False
        self.fetcher_installed = False
        self.started = False
        self.file = self.stale_log      # simulated /var/log/sshx.log

    async def exec(self, name, command, timeout=60, check=True):
        rc, out, err = self._exec(name, command)
        if check and rc != 0:  # real backends raise on non-zero rc
            raise CommandError(f"command failed (rc={rc}): {err}", rc=rc, stderr=err)
        return rc, out, err

    def _exec(self, name, command):
        if f"test -x {sshx.SSHX_BIN}" in command:
            rc = 0 if (self.has_binary or self.installed) else 1
            return rc, "", ""
        if "mktemp" in command:  # the installer fetch script
            self.installed = True
            return 0, "", ""
        if "command -v curl" in command and "wget" in command:
            return (0, "", "") if self.has_fetcher else (1, "", "")
        if "apt-get" in command or "apk add" in command:
            if self.fetcher_installable:
                self.fetcher_installed = True
                return 0, "", ""
            return 1, "", "apt-get failed"
        if "pkill -x sshx" in command:
            self.started = True
            # rm -f wipes the file, then the fresh sshx writes its own log
            self.file = self.session_log
            return 0, "", ""
        if command.startswith(f"cat {sshx.SSHX_LOG}"):
            self.polls += 1
            if self.url_after is not None and self.polls >= self.url_after:
                self.file = f"session ready\n{URL}\n"
            return 0, self.file, ""
        if "pgrep -x sshx" in command:
            if self.die_at is not None and self.polls >= self.die_at:
                return 1, "", ""
            return 0, "", ""
        return 0, "", ""


async def test_returns_url_when_reported():
    backend = FakeSSHXBackend(url_after=2)
    url = await sshx.start_sshx(
        backend, "c1", "debian", url_timeout=30, poll_interval=0.01
    )
    assert url == URL


async def test_dead_process_fails_fast_with_log_tail():
    backend = FakeSSHXBackend(die_at=1, session_log="panic: dial tcp: timeout")
    with pytest.raises(sshx.SSHXError) as exc:
        await sshx.start_sshx(
            backend, "c2", "debian", url_timeout=30, poll_interval=0.01
        )
    message = str(exc.value)
    assert "exited without reporting" in message
    assert "panic: dial tcp" in message


async def test_timeout_mentions_window_and_log_tail():
    backend = FakeSSHXBackend(session_log="waiting for network")
    with pytest.raises(sshx.SSHXError) as exc:
        await sshx.start_sshx(
            backend, "c3", "debian", url_timeout=0.5, poll_interval=0.05
        )
    message = str(exc.value)
    assert "did not report an access URL" in message
    assert "waiting for network" in message


async def test_stale_log_is_removed_before_start():
    # A stale URL from a previous session must never be returned.
    backend = FakeSSHXBackend(has_binary=True, url_after=None, stale_log=URL)
    with pytest.raises(sshx.SSHXError):
        await sshx.start_sshx(
            backend, "c4", "debian", url_timeout=0.3, poll_interval=0.05
        )
    assert backend.started  # a fresh nohup start was issued


async def test_binary_reused_when_present():
    backend = FakeSSHXBackend(has_binary=True, url_after=1)
    await sshx.start_sshx(
        backend, "c5", "debian", url_timeout=10, poll_interval=0.01
    )
    assert not backend.installed  # no re-download of the binary


async def test_fetcher_installed_for_images_without_curl():
    backend = FakeSSHXBackend(has_binary=False, has_fetcher=False, url_after=1)
    await sshx.start_sshx(
        backend, "c6", "alpine", url_timeout=10, poll_interval=0.01
    )
    assert backend.fetcher_installed
    assert backend.installed


async def test_missing_fetcher_and_uninstallable_raises_clear_error():
    backend = FakeSSHXBackend(has_binary=False, has_fetcher=False,
                              fetcher_installable=False)
    with pytest.raises(sshx.SSHXError) as exc:
        await sshx.ensure_binary(backend, "c7", "alpine")
    assert "curl" in str(exc.value)


async def test_is_running_and_get_url_and_stop():
    backend = FakeSSHXBackend(has_binary=True, url_after=None)
    assert await sshx.is_running(backend, "c8") is True
    assert await sshx.get_url(backend, "c8") == ""
    await sshx.stop_sshx(backend, "c8")
