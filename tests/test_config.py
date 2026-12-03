"""Tests for bot.config: prefix rules, admin parsing and env loading."""
from __future__ import annotations

import pytest

from bot.config import ConfigError, load_config, normalize_prefix, parse_admin_ids


@pytest.mark.parametrize("value", ["!", "?", "$v", "..f", "fvs>"])
def test_normalize_prefix_accepts_valid(value):
    assert normalize_prefix(value) == value


@pytest.mark.parametrize(
    "value", ["", "   ", "toolong!", "a b", "!`x", "<@123", "/cmd", "@everyone"]
)
def test_normalize_prefix_rejects_invalid(value):
    with pytest.raises(ConfigError):
        normalize_prefix(value)


def test_parse_admin_ids_variants():
    assert parse_admin_ids("111222333444555") == ["111222333444555"]
    assert parse_admin_ids("111222333444555, 999888777666555") == [
        "111222333444555",
        "999888777666555",
    ]
    assert parse_admin_ids("<@111222333444555>") == ["111222333444555"]


@pytest.mark.parametrize("value", ["abc", "123", "111222333444555, oops"])
def test_parse_admin_ids_rejects_invalid(value):
    with pytest.raises(ConfigError):
        parse_admin_ids(value)


def test_parse_admin_ids_empty_is_allowed():
    assert parse_admin_ids("") == []


def make_env_file(tmp_path, **overrides):
    values = {
        "DISCORD_TOKEN": "a" * 70,
        "BOT_PREFIX": "!",
        "MAIN_ADMIN_ID": "111222333444555",
    }
    values.update(overrides)
    path = tmp_path / ".env"
    path.write_text("\n".join(f"{k}={v}" for k, v in values.items()))
    return path


def test_load_config_success(tmp_path, monkeypatch):
    env = make_env_file(tmp_path)
    monkeypatch.setenv("FORGEVPS_ENV", str(env))
    config = load_config()
    assert config.prefix == "!"
    assert config.main_admin_ids == ["111222333444555"]
    assert config.db_path == "/var/lib/forgevps/forgevps.db"


def test_load_config_defaults_and_limits(tmp_path, monkeypatch):
    env = make_env_file(tmp_path, MAX_VPS_PER_USER="3", DEFAULT_EXPIRY_DAYS="7")
    monkeypatch.setenv("FORGEVPS_ENV", str(env))
    config = load_config()
    assert config.max_vps_per_user == 3
    assert config.default_expiry_days == 7


def test_load_config_missing_token(tmp_path, monkeypatch):
    env = make_env_file(tmp_path, DISCORD_TOKEN="")
    monkeypatch.setenv("FORGEVPS_ENV", str(env))
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    with pytest.raises(ConfigError):
        load_config()


def test_load_config_short_token(tmp_path, monkeypatch):
    env = make_env_file(tmp_path, DISCORD_TOKEN="short")
    monkeypatch.setenv("FORGEVPS_ENV", str(env))
    with pytest.raises(ConfigError):
        load_config()


def test_load_config_missing_admin(tmp_path, monkeypatch):
    env = make_env_file(tmp_path, MAIN_ADMIN_ID="")
    monkeypatch.setenv("FORGEVPS_ENV", str(env))
    with pytest.raises(ConfigError):
        load_config()


def test_public_dict_never_contains_token(tmp_path, monkeypatch):
    env = make_env_file(tmp_path)
    monkeypatch.setenv("FORGEVPS_ENV", str(env))
    config = load_config()
    assert "a" * 70 not in str(config.public_dict())
