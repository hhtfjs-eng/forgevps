"""Small formatting helpers used by the UI layer."""
from __future__ import annotations

from typing import Optional


def fmt_bytes(num) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit in ("B", "KiB"):
                return f"{value:.0f} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def fmt_expiry(expiration: Optional[str]) -> str:
    if not expiration:
        return "unknown"
    try:
        return str(expiration)[:19].replace("T", " ")
    except Exception:
        return "unknown"
