"""Tests for schema migrations and the backup helper."""
from __future__ import annotations

import aiosqlite
import pytest

from bot.database import Database, apply_migrations

EXPECTED_TABLES = {
    "admins",
    "nodes",
    "vps",
    "settings",
    "deployment_logs",
    "health_checks",
    "tunnels",
    "audit_logs",
}


async def make_db(tmp_path):
    db = Database(str(tmp_path / "forgevps.db"))
    await db.connect()
    return db


async def test_migrations_create_tables(tmp_path):
    db = await make_db(tmp_path)
    try:
        version = await apply_migrations(db)
        assert version == 2
        rows = await db.fetchall("SELECT name FROM sqlite_master WHERE type = 'table'")
        names = {row["name"] for row in rows}
        assert EXPECTED_TABLES <= names
    finally:
        await db.close()


async def test_migrations_idempotent(tmp_path):
    db = await make_db(tmp_path)
    try:
        await apply_migrations(db)
        await apply_migrations(db)
        row = await db.fetchone(
            "SELECT value FROM settings WHERE key = 'schema_version'"
        )
        assert row["value"] == "2"
        rows = await db.fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'idx_%'"
        )
        assert len(rows) >= 7
    finally:
        await db.close()


async def test_vps_insert_roundtrip(tmp_path):
    db = await make_db(tmp_path)
    try:
        await apply_migrations(db)
        await db.execute("INSERT OR IGNORE INTO nodes(id, name, created_at) VALUES(1, 'local', '2026-01-01')")
        cursor = await db.execute(
            "INSERT INTO vps(owner_id, node_id, container_name, os, ram_mb, cpu, disk_gb, "
            "status, suspended, created_at) VALUES(?,?,?,?,?,?,?,?,0,?)",
            ("111222333444555", 1, "fvs-ab12", "ubuntu24", 1024, 1, 10, "running",
             "2026-01-01T00:00:00+00:00"),
        )
        vps_id = cursor.lastrowid
        row = await db.fetchone("SELECT * FROM vps WHERE id = ?", (vps_id,))
        assert row["container_name"] == "fvs-ab12"
        assert row["suspended"] == 0
    finally:
        await db.close()


async def test_backup_creates_file(tmp_path):
    db = await make_db(tmp_path)
    try:
        await apply_migrations(db)
        destination = tmp_path / "backups" / "copy.db"
        result = await db.backup(str(destination))
        assert result.exists() and result.stat().st_size > 0
    finally:
        await db.close()


async def test_unique_container_name(tmp_path):
    db = await make_db(tmp_path)
    try:
        await apply_migrations(db)
        await db.execute("INSERT OR IGNORE INTO nodes(id, name, created_at) VALUES(1, 'local', 'x')")
        sql = (
            "INSERT INTO vps(owner_id, node_id, container_name, os, ram_mb, cpu, disk_gb, "
            "status, suspended, created_at) VALUES(?,?,?,?,?,?,?,?,0,?)"
        )
        params = ("1", 1, "fvs-dup", "debian12", 512, 1, 5, "running", "2026-01-01")
        await db.execute(sql, params)
        with pytest.raises(aiosqlite.IntegrityError):
            await db.execute(sql, params)
    finally:
        await db.close()
