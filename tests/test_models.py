"""Tests for the VPS model helpers."""
from __future__ import annotations

from bot.database.models import VPS


def make_row(**overrides):
    row = {
        "id": 3,
        "owner_id": "111222333444555",
        "node_id": 1,
        "container_name": "fvs-ab12",
        "os": "ubuntu24",
        "ram_mb": 1024,
        "cpu": 1,
        "disk_gb": 10,
        "status": "running",
        "suspended": 0,
        "created_at": "2026-01-01T00:00:00+00:00",
        "expiration_at": "2026-02-01T00:00:00+00:00",
        "root_password": "hunter2secret",
        "backend": "incus",
        "config": "",
        "deployment_ms": 1234,
        "ssh_ready": 1,
        "last_error": None,
        "reinstall_count": 0,
    }
    row.update(overrides)
    return row


def test_from_row_maps_fields():
    vps = VPS.from_row(make_row())
    assert vps.id == 3
    assert vps.container_name == "fvs-ab12"
    assert vps.ssh_ready is True
    assert vps.suspended is False
    assert vps.deployment_ms == 1234


def test_public_dict_excludes_password():
    vps = VPS.from_row(make_row())
    data = vps.public_dict()
    assert "root_password" not in data
    assert "hunter2secret" not in str(data)


def test_config_text_formatting():
    vps = VPS.from_row(make_row())
    assert vps.config_text == "1GB RAM / 1 CPU / 10GB Disk"
