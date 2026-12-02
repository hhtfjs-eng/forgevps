"""ForgeVPS configuration.

Secrets are read from a protected environment file (default ``/root/.env``)
and are never written to logs.  The command prefix is validated once here and
used by every command through the bot instance.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

try:  # pragma: no cover - dependency is always installed by the installer
    from dotenv import dotenv_values
except Exception:  # pragma: no cover
    dotenv_values = None

APP_NAME = "ForgeVPS"
APP_VERSION = "1.0.0"
DEFAULT_DB_PATH = "/var/lib/forgevps/forgevps.db"
DEFAULT_DATA_DIR = "/var/lib/forgevps"


class ConfigError(RuntimeError):
    """Raised when the configuration is missing or invalid."""


def _candidate_env_files() -> List[Path]:
    paths: List[Path] = []
    explicit = os.environ.get("FORGEVPS_ENV")
    if explicit:
        paths.append(Path(explicit))
    paths.extend(
        [
            Path("/root/.env"),
            Path.home() / ".config" / "forgevps" / ".env",
            Path(__file__).resolve().parent.parent / ".env",
        ]
    )
    result: List[Path] = []
    seen = set()
    for path in paths:
        key = str(path)
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result


def _is_readable(path: Path) -> bool:
    """True when the path can be stat'ed and is a regular file.

    Unreadable candidates (e.g. /root/.env as a non-root user) are treated
    as missing instead of raising PermissionError.
    """
    try:
        return path.is_file()
    except OSError:
        return False


def _load_raw() -> Dict[str, str]:
    raw: Dict[str, str] = {}
    if dotenv_values is not None:
        for path in _candidate_env_files():
            if _is_readable(path):
                try:
                    values = dotenv_values(path)
                except Exception:
                    values = None
                if values:
                    raw.update({k: v for k, v in values.items() if v is not None})
    # Real environment variables win over file values for our own keys.
    for key, value in os.environ.items():
        if key.startswith(("DISCORD_", "BOT_", "FORGEVPS_")):
            raw[key] = value
    return raw


def normalize_prefix(value: str) -> str:
    """Validate and normalise a message-command prefix."""
    value = str(value if value is not None else "").strip()
    if not value:
        raise ConfigError("Prefix cannot be empty.")
    if len(value) > 5:
        raise ConfigError("Prefix must be 1-5 characters.")
    if any(ch.isspace() for ch in value):
        raise ConfigError("Prefix cannot contain whitespace.")
    if "`" in value:
        raise ConfigError("Prefix cannot contain backticks.")
    if value.startswith("<@") or value in {"@everyone", "@here"}:
        raise ConfigError("Mention prefixes are not supported.")
    if value.startswith("/"):
        raise ConfigError("Slash-style prefixes are not supported.")
    return value


def parse_admin_ids(value: str) -> List[str]:
    """Parse one or more Discord user IDs separated by commas or spaces."""
    ids: List[str] = []
    for part in re.split(r"[\s,;]+", str(value or "")):
        if not part:
            continue
        part = part.strip("<@!> ")
        if not part.isdigit() or not (15 <= len(part) <= 22):
            raise ConfigError(f"Invalid Discord user ID: {part}")
        if part not in ids:
            ids.append(part)
    return ids


def _bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _int(value, default: int, minimum: int = None, maximum: int = None) -> int:
    try:
        result = int(str(value).strip())
    except (TypeError, ValueError):
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


@dataclass
class BotConfig:
    token: str
    prefix: str
    main_admin_ids: List[str]
    server_ip: str = ""
    storage_pool: str = ""
    backend: str = "auto"
    db_path: str = DEFAULT_DB_PATH
    data_dir: str = DEFAULT_DATA_DIR
    log_level: str = "INFO"
    default_expiry_days: int = 30
    max_vps_per_user: int = 5
    tunnel_enabled: bool = True
    cloudflare_token: str = ""
    ai_enabled: bool = True
    ai_interval: int = 90
    ai_cooldown: int = 600
    purge_after_days: int = 3
    cloudflare_quick: bool = False

    def public_dict(self) -> Dict[str, object]:
        """Configuration view that is safe to log or show in Discord."""
        return {
            "prefix": self.prefix,
            "main_admin_count": len(self.main_admin_ids),
            "server_ip": self.server_ip,
            "storage_pool": self.storage_pool,
            "backend": self.backend,
            "db_path": self.db_path,
        }


def load_config() -> BotConfig:
    """Load and validate the configuration, raising ``ConfigError`` on problems."""
    raw = _load_raw()

    token = str(raw.get("DISCORD_TOKEN", "")).strip()
    if not token:
        raise ConfigError("DISCORD_TOKEN is not set. Run the installer or create /root/.env.")
    if any(ch.isspace() for ch in token):
        raise ConfigError("DISCORD_TOKEN contains whitespace.")
    if len(token) < 40:
        raise ConfigError("DISCORD_TOKEN looks too short to be a valid bot token.")

    prefix = normalize_prefix(raw.get("BOT_PREFIX", "!"))
    main_admins = parse_admin_ids(raw.get("MAIN_ADMIN_ID", ""))
    if not main_admins:
        raise ConfigError("MAIN_ADMIN_ID must contain at least one Discord user ID.")

    db_path = str(raw.get("DB_PATH", DEFAULT_DB_PATH)).strip() or DEFAULT_DB_PATH
    return BotConfig(
        token=token,
        prefix=prefix,
        main_admin_ids=main_admins,
        server_ip=str(raw.get("SERVER_IP", "")).strip(),
        storage_pool=str(raw.get("STORAGE_POOL", "")).strip(),
        backend=str(raw.get("LXD_BACKEND", "auto")).strip().lower() or "auto",
        db_path=db_path,
        data_dir=str(raw.get("DATA_DIR", DEFAULT_DATA_DIR)).strip() or DEFAULT_DATA_DIR,
        log_level=str(raw.get("LOG_LEVEL", "INFO")).strip().upper() or "INFO",
        default_expiry_days=_int(raw.get("DEFAULT_EXPIRY_DAYS"), 30, 1, 3650),
        max_vps_per_user=_int(raw.get("MAX_VPS_PER_USER"), 5, 1, 100),
        tunnel_enabled=_bool(raw.get("TUNNEL_ENABLED"), True),
        cloudflare_token=str(raw.get("CLOUDFLARE_TUNNEL_TOKEN", "")).strip(),
        ai_enabled=_bool(raw.get("AI_AGENT_ENABLED"), True),
        ai_interval=_int(raw.get("AI_AGENT_INTERVAL"), 90, 30, 3600),
        ai_cooldown=_int(raw.get("AI_AGENT_COOLDOWN"), 600, 120, 86400),
        purge_after_days=_int(raw.get("PURGE_AFTER_DAYS"), 3, 0, 3650),
        cloudflare_quick=_bool(raw.get("CLOUDFLARE_QUICK"), False),
    )
