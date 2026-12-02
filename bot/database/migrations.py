"""Versioned, additive schema migrations for ForgeVPS."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .database import Database

SCHEMA_VERSION = 2

log = logging.getLogger(__name__)

V1_TABLES = """
CREATE TABLE IF NOT EXISTS admins (
    user_id TEXT PRIMARY KEY,
    added_by TEXT DEFAULT '',
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    backend TEXT NOT NULL DEFAULT 'lxc',
    storage_pool TEXT DEFAULT '',
    public_ip TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id TEXT NOT NULL,
    node_id INTEGER NOT NULL REFERENCES nodes(id),
    container_name TEXT NOT NULL UNIQUE,
    os TEXT NOT NULL,
    ram_mb INTEGER NOT NULL,
    cpu INTEGER NOT NULL,
    disk_gb INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'creating',
    suspended INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expiration_at TEXT,
    root_password TEXT,
    backend TEXT NOT NULL DEFAULT 'lxc',
    config TEXT NOT NULL DEFAULT '',
    deployment_ms INTEGER,
    ssh_ready INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    reinstall_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS deployment_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vps_id INTEGER NOT NULL REFERENCES vps(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    message TEXT DEFAULT '',
    elapsed_ms INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS health_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vps_id INTEGER NOT NULL REFERENCES vps(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    details TEXT DEFAULT '',
    actions TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tunnels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vps_id INTEGER NOT NULL REFERENCES vps(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    url TEXT DEFAULT '',
    host TEXT DEFAULT '',
    port INTEGER,
    status TEXT NOT NULL DEFAULT 'starting',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id TEXT DEFAULT '',
    action TEXT NOT NULL,
    target TEXT DEFAULT '',
    details TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
"""

V2_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_vps_owner ON vps(owner_id);
CREATE INDEX IF NOT EXISTS idx_vps_status ON vps(status);
CREATE INDEX IF NOT EXISTS idx_vps_expiration ON vps(expiration_at);
CREATE INDEX IF NOT EXISTS idx_tunnels_vps ON tunnels(vps_id);
CREATE INDEX IF NOT EXISTS idx_health_vps ON health_checks(vps_id);
CREATE INDEX IF NOT EXISTS idx_deployment_vps ON deployment_logs(vps_id);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at);
"""


def utcnow() -> str:
    """Current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


async def apply_migrations(db: Database) -> int:
    """Apply pending migrations in order and return the resulting schema version."""
    # The settings table must exist before we can read the stored version.
    await db.executescript(
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);"
    )
    row = await db.fetchone("SELECT value FROM settings WHERE key = 'schema_version'")
    current = int(row["value"]) if row and row["value"] else 0

    if current < 1:
        await db.executescript(V1_TABLES)
        # Seed the single local node so foreign keys on vps.node_id work
        # out of the box (row is updated with real backend info at startup).
        await db.execute(
            "INSERT OR IGNORE INTO nodes(id, name, backend, created_at) "
            "VALUES(1, 'local', 'lxc', ?)",
            (utcnow(),),
        )
        current = 1
        log.info("Applied schema migration v1 (base tables)")
    if current < SCHEMA_VERSION:
        await db.executescript(V2_INDEXES)
        current = SCHEMA_VERSION
        log.info("Applied schema migration v2 (indexes)")

    await db.execute(
        "INSERT INTO settings(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(current),),
    )
    return current
