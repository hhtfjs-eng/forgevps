"""LXD / Incus container backend abstraction (local node only).

Every operation is executed as a real subprocess against the detected
``incus`` or ``lxd`` binary.  Nothing in this module fabricates results:
failures raise :class:`CommandError` with the actual stderr text.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import shlex
import shutil
from typing import Dict, List, Optional, Sequence, Tuple

log = logging.getLogger(__name__)

GIB = 1024 * 1024 * 1024
MIB = 1024 * 1024


class BackendError(RuntimeError):
    """Base class for backend problems."""


class BackendUnavailableError(BackendError):
    """No usable LXD/Incus daemon was found on this host."""


class CommandError(BackendError):
    """A backend command returned a non-zero exit code or timed out."""

    def __init__(self, message: str, rc: int = -1, stderr: str = ""):
        super().__init__(message)
        self.rc = rc
        self.stderr = stderr


def _parse_csv(text: str) -> List[List[str]]:
    return [row for row in csv.reader(io.StringIO(text)) if row]


class ContainerBackend:
    """Thin async wrapper around the ``incus`` / ``lxd`` CLI."""

    def __init__(self, binary: str, storage_pool: str = ""):
        self.binary = binary
        self.storage_pool = storage_pool or ""

    # ------------------------------------------------------------------ core

    async def _run(
        self,
        args: Sequence[str],
        timeout: float = 30,
        check: bool = True,
    ) -> Tuple[int, str, str]:
        argv = [self.binary, *args]
        log.debug("backend exec: %s", shlex.join(argv))
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise CommandError(
                f"{self.binary} {shlex.join(args[:3])} timed out after {timeout:.0f}s",
                rc=-1,
            ) from None
        text_out = out.decode(errors="replace")
        text_err = err.decode(errors="replace")
        if check and proc.returncode != 0:
            raise CommandError(
                f"{self.binary} {shlex.join(args[:3])} failed "
                f"(rc={proc.returncode}): {text_err.strip() or text_out.strip()[:400]}",
                rc=proc.returncode,
                stderr=text_err,
            )
        return proc.returncode, text_out, text_err

    async def check_daemon(self) -> None:
        await self._run(["list", "--format=csv", "-c", "n"], timeout=20)

    # -------------------------------------------------------------- detection

    async def detect_storage_pool(self) -> str:
        rc, out, _ = await self._run(
            ["storage", "list", "--format=csv", "-c", "n"], timeout=20
        )
        for row in _parse_csv(out):
            name = row[0].strip()
            if name:
                return name
        raise BackendError("No storage pool found. Run the installer to initialise one.")

    async def storage_resources(self, pool: str) -> Dict[str, Optional[int]]:
        """Real free/total bytes of a storage pool (None when unsupported)."""
        rc, out, _ = await self._run(
            ["query", f"/1.0/storage-pools/{pool}/resources"], timeout=20
        )
        if rc != 0:
            return {"used": None, "total": None}
        try:
            data = json.loads(out)
            space = data.get("space") or {}
            return {
                "used": int(space["used"]) if space.get("used") is not None else None,
                "total": int(space["total"]) if space.get("total") is not None else None,
            }
        except (ValueError, KeyError):
            return {"used": None, "total": None}

    # ------------------------------------------------------------- instances

    async def list_instances(self) -> List[Dict[str, str]]:
        rc, out, _ = await self._run(
            ["list", "--format=csv", "-c", "ns4"], timeout=25
        )
        result: List[Dict[str, str]] = []
        for row in _parse_csv(out):
            result.append(
                {
                    "name": row[0].strip() if len(row) > 0 else "",
                    "status": row[1].strip() if len(row) > 1 else "",
                    "ipv4": row[2].strip() if len(row) > 2 else "",
                }
            )
        return result

    async def instance_status(self, name: str) -> str:
        rc, out, _ = await self._run(
            ["list", name, "--format=csv", "-c", "s"], timeout=20
        )
        rows = _parse_csv(out)
        if not rows:
            return "missing"
        return rows[0][0].strip() or "missing"

    async def create(
        self,
        name: str,
        image: str,
        *,
        ram_mb: int,
        cpu: int,
        storage_pool: str,
    ) -> None:
        # ``launch`` downloads-and-caches a missing image by itself, so no
        # separate pre-pull step is ever needed.  --quiet skips progress bars.
        args = [
            "launch",
            "--quiet",
            image,
            name,
            "--storage",
            storage_pool,
            "--config",
            f"limits.memory={ram_mb}MiB",
            "--config",
            "limits.memory.enforce=hard",
            "--config",
            f"limits.cpu={cpu}",
        ]
        await self._run(args, timeout=240)

    async def set_disk_limit(self, name: str, size_gb: int) -> bool:
        """Best-effort root disk size limit (requires a resizable pool)."""
        rc, _, err = await self._run(
            ["config", "device", "override", name, "root", f"size={size_gb}GiB"],
            timeout=20,
            check=False,
        )
        if rc != 0:
            log.info(
                "Disk size limit for %s not applied (pool likely cannot resize): %s",
                name,
                err.strip()[:200],
            )
        return rc == 0

    async def delete(self, name: str, force: bool = True) -> bool:
        status = await self.instance_status(name)
        if status == "missing":
            return False
        args = ["delete", name] + (["--force"] if force else [])
        await self._run(args, timeout=90)
        return True

    async def start(self, name: str) -> None:
        await self._run(["start", name], timeout=60)

    async def stop(self, name: str, force: bool = False) -> None:
        args = ["stop", name] + (["--force"] if force else [])
        await self._run(args, timeout=60)

    async def restart(self, name: str) -> None:
        await self._run(["restart", name], timeout=90)

    async def exec(
        self,
        name: str,
        command: str,
        timeout: float = 60,
        check: bool = True,
    ) -> Tuple[int, str, str]:
        return await self._run(
            ["exec", name, "--", "sh", "-c", command], timeout=timeout, check=check
        )

    async def query_state(self, name: str) -> Dict:
        for path in (f"/1.0/instances/{name}/state", f"/1.0/containers/{name}/state"):
            rc, out, err = await self._run(["query", path], timeout=15, check=False)
            if rc == 0:
                try:
                    return json.loads(out)
                except ValueError as exc:
                    raise CommandError(f"Malformed state JSON for {name}: {exc}") from exc
        raise CommandError(f"Cannot query state of {name}: {err.strip()[:300]}")

    async def get_ipv4(self, name: str) -> str:
        for inst in await self.list_instances():
            if inst["name"] == name:
                for addr in inst["ipv4"].split(","):
                    addr = addr.strip()
                    if addr and not addr.startswith("169.254"):
                        return addr
                return ""
        return ""

    async def wait_running(self, name: str, timeout: float = 20) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            status = await self.instance_status(name)
            if status.lower() == "running":
                return status
            await asyncio.sleep(0.3)
        return await self.instance_status(name)

    async def wait_ipv4(self, name: str, timeout: float = 6) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            ip = await self.get_ipv4(name)
            if ip:
                return ip
            await asyncio.sleep(0.25)
        return ""

    # --------------------------------------------------------------- images

    async def cached_images(self) -> set:
        rc, out, _ = await self._run(
            ["image", "list", "--format=csv", "-c", "af"], timeout=20
        )
        images: set = set()
        for row in _parse_csv(out):
            for cell in row:
                for token in cell.split(","):
                    token = token.strip()
                    if not token:
                        continue
                    # aliases look like "name (fingerprint)" or plain names
                    name = token.split(" ")[0].split("(")[0].strip()
                    if name:
                        images.add(name)
                    if len(token) >= 12 and " " not in token and "(" not in token:
                        images.add(token)
        return images

    async def image_available(self, ref: str) -> bool:
        """True when the image exists locally or on its remote (no download)."""
        try:
            await self._run(["image", "info", ref], timeout=15)
            return True
        except CommandError:
            return False

    async def pull_image(self, ref: str, alias: str) -> None:
        log.info("Pre-pulling image %s as alias %s", ref, alias)
        await self._run(["image", "copy", ref, "local:", "--alias", alias], timeout=900)


async def detect_backend(
    preferred: str = "auto", storage_pool: str = ""
) -> ContainerBackend:
    """Detect the local LXD/Incus daemon and return a ready backend."""
    pref = (preferred or "auto").lower()
    if pref == "auto":
        candidates = ["incus", "lxd"]
    elif pref == "incus":
        candidates = ["incus"]
    elif pref in ("lxd", "lxc"):
        candidates = ["lxd"]
    else:
        raise BackendError(
            f"Unsupported LXD_BACKEND value {preferred!r} (allowed: auto|incus|lxd)"
        )

    for binary in candidates:
        path = shutil.which(binary)
        if not path:
            continue
        backend = ContainerBackend(binary, storage_pool)
        try:
            await backend.check_daemon()
        except CommandError as exc:
            raise BackendUnavailableError(
                f"{binary} is installed but its daemon is not reachable: {exc}"
            ) from exc
        if not backend.storage_pool:
            try:
                backend.storage_pool = await backend.detect_storage_pool()
            except BackendError as exc:
                raise BackendUnavailableError(str(exc)) from exc
        log.info(
            "Using container backend: %s (pool=%s)", backend.binary, backend.storage_pool
        )
        return backend

    raise BackendUnavailableError(
        "Neither incus nor lxd was found on this host. "
        "Run the ForgeVPS installer to install and initialise a backend."
    )
