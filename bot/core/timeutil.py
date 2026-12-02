"""Time helpers shared across ForgeVPS."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_in_future(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def iso_in_past(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(str(value))


def is_past(value: str) -> bool:
    try:
        return parse_iso(value) <= utcnow()
    except (TypeError, ValueError):
        return False


def human_remaining(value: str) -> str:
    """Human readable time left until the ISO timestamp (or 'expired')."""
    try:
        delta = parse_iso(value) - utcnow()
    except (TypeError, ValueError):
        return "unknown"
    if delta.total_seconds() <= 0:
        return "expired"
    total_minutes = int(delta.total_seconds() // 60)
    days, rem = divmod(total_minutes, 60 * 24)
    hours, minutes = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"
