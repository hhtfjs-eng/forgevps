"""Deployment service tests with a fake backend (no real LXD needed)."""
from __future__ import annotations

import pytest

from bot.config import BotConfig
from bot.core import resources
from bot.core.containers import CommandError
from bot.core.deployment import DeploymentError, DeploymentService, generate_password
from bot.database import Database, apply_migrations


class FakeBackend:
    binary = "fake-lxd"
    storage_pool = "pool0"

    def __init__(self, fail_create=False):
        self.instances = {}
        self.created = []
        self.deleted = []
        self.disk_limits = {}
        self.fail_create = fail_create

    async def instance_status(self, name):
        return self.instances.get(name, "missing")

    async def create(self, name, image, *, ram_mb, cpu, storage_pool):
        if self.fail_create:
            raise CommandError("fake failure", rc=1, stderr="boom")
        self.instances[name] = "Running"
        self.created.append((name, image, ram_mb, cpu))

    async def delete(self, name, force=True):
        self.deleted.append(name)
        return self.instances.pop(name, None) is not None

    async def start(self, name):
        self.instances[name] = "Running"

    async def stop(self, name, force=False):
        self.instances[name] = "Stopped"

    async def restart(self, name):
        self.instances[name] = "Running"

    async def set_disk_limit(self, name, size_gb):
        self.disk_limits[name] = size_gb
        return True

    async def wait_ipv4(self, name, timeout=6):
        return "10.0.0.5" if name in self.instances else ""

    async def cached_images(self):
        return {"ubuntu24"}

    async def pull_image(self, ref, alias):
        return None

    async def storage_resources(self, pool):
        return {"used": None, "total": None}


def make_config():
    return BotConfig(token="a" * 70, prefix="!", main_admin_ids=["111222333444555"])


async def make_service(tmp_path, monkeypatch, fail_create=False):
    monkeypatch.setattr(
        resources, "host_memory", lambda: {"total": 8 * 1024**3, "available": 4 * 1024**3}
    )
    db = Database(str(tmp_path / "test.db"))
    await db.connect()
    await apply_migrations(db)
    backend = FakeBackend(fail_create=fail_create)
    service = DeploymentService(db, backend, make_config(), catalog=None)
    return db, backend, service


async def test_generate_password_shape():
    password = generate_password()
    assert len(password) == 16
    allowed = set("23456789abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ")
    assert set(password) <= allowed


async def test_create_vps_success(tmp_path, monkeypatch):
    db, backend, service = await make_service(tmp_path, monkeypatch)
    try:
        vps = await service.create_vps("111222333444555", "ubuntu24", 1024, 1, 10, 7)
        assert vps.status == "running"
        assert vps.container_name.startswith("fvs-")
        assert vps.root_password and len(vps.root_password) == 16
        assert vps.deployment_ms is not None and vps.deployment_ms >= 0
        row = await db.fetchone("SELECT * FROM vps WHERE id = ?", (vps.id,))
        assert row["status"] == "running"
        logs = await db.fetchall(
            "SELECT * FROM deployment_logs WHERE vps_id = ?", (vps.id,)
        )
        assert any(entry["stage"] == "create" for entry in logs)
        audits = await db.fetchall("SELECT * FROM audit_logs WHERE action = 'vps.create'")
        assert audits
        assert backend.disk_limits[vps.container_name] == 10
    finally:
        await db.close()


async def test_create_vps_failure_records_error(tmp_path, monkeypatch):
    db, backend, service = await make_service(tmp_path, monkeypatch, fail_create=True)
    try:
        with pytest.raises(DeploymentError):
            await service.create_vps("111222333444555", "ubuntu24", 1024, 1, 10, 7)
        row = await db.fetchone(
            "SELECT * FROM vps WHERE status = 'failed' ORDER BY id DESC LIMIT 1"
        )
        assert row is not None
        assert "fake failure" in (row["last_error"] or "")
    finally:
        await db.close()


async def test_reinstall_resets_state(tmp_path, monkeypatch):
    db, backend, service = await make_service(tmp_path, monkeypatch)
    try:
        vps = await service.create_vps("111222333444555", "ubuntu24", 1024, 1, 10, 7)
        await db.execute(
            "INSERT INTO tunnels(vps_id, kind, url, host, port, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (vps.id, "pinggy", "tcp://x:1", "x", 1, "active", "2026-01-01", "2026-01-01"),
        )
        old_password = vps.root_password
        fresh = await service.reinstall(vps)
        assert fresh.reinstall_count == 1
        assert fresh.root_password != old_password
        assert fresh.ssh_ready is False
        rows = await db.fetchall("SELECT * FROM tunnels WHERE vps_id = ?", (vps.id,))
        assert rows == []
        assert vps.container_name in backend.deleted
    finally:
        await db.close()


async def test_set_power_updates_status(tmp_path, monkeypatch):
    db, backend, service = await make_service(tmp_path, monkeypatch)
    try:
        vps = await service.create_vps("111222333444555", "ubuntu24", 1024, 1, 10, 7)
        status = await service.set_power(vps, "stop")
        assert status == "stopped"
        row = await db.fetchone("SELECT status FROM vps WHERE id = ?", (vps.id,))
        assert row["status"] == "stopped"
        status = await service.set_power(vps, "start")
        assert status == "running"
    finally:
        await db.close()


async def test_delete_vps_removes_row(tmp_path, monkeypatch):
    db, backend, service = await make_service(tmp_path, monkeypatch)
    try:
        vps = await service.create_vps("111222333444555", "ubuntu24", 1024, 1, 10, 7)
        await service.delete_vps(vps)
        row = await db.fetchone("SELECT * FROM vps WHERE id = ?", (vps.id,))
        assert row is None
        assert vps.container_name in backend.deleted
    finally:
        await db.close()
