"""Typed row helpers for ForgeVPS database records."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class VPS:
    id: int
    owner_id: str
    node_id: int
    container_name: str
    os: str
    ram_mb: int
    cpu: int
    disk_gb: int
    status: str
    suspended: bool
    created_at: str
    expiration_at: Optional[str]
    root_password: Optional[str]
    backend: str = "lxc"
    config: str = ""
    deployment_ms: Optional[int] = None
    ssh_ready: bool = False
    last_error: Optional[str] = None
    reinstall_count: int = 0

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "VPS":
        return cls(
            id=int(row["id"]),
            owner_id=str(row["owner_id"]),
            node_id=int(row["node_id"]),
            container_name=str(row["container_name"]),
            os=str(row["os"]),
            ram_mb=int(row["ram_mb"]),
            cpu=int(row["cpu"]),
            disk_gb=int(row["disk_gb"]),
            status=str(row["status"]),
            suspended=bool(row["suspended"]),
            created_at=str(row["created_at"]),
            expiration_at=row.get("expiration_at"),
            root_password=row.get("root_password"),
            backend=str(row.get("backend") or "lxc"),
            config=str(row.get("config") or ""),
            deployment_ms=row.get("deployment_ms"),
            ssh_ready=bool(row.get("ssh_ready")),
            last_error=row.get("last_error"),
            reinstall_count=int(row.get("reinstall_count") or 0),
        )

    @property
    def config_text(self) -> str:
        return f"{self.ram_mb // 1024}GB RAM / {self.cpu} CPU / {self.disk_gb}GB Disk"

    def public_dict(self) -> Dict[str, Any]:
        data = dict(self.__dict__)
        data.pop("root_password", None)
        return data
