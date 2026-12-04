"""Tests for !create argument parsing (@user, GB-smart RAM, clamping)."""
from __future__ import annotations

import pytest

from bot.commands.common import UserInputError, clamp
from bot.commands.create import parse_create_args, smart_ram_mb


def test_plain_positional_args():
    parsed = parse_create_args(["ubuntu24", "1", "1", "1", "30"])
    assert parsed == {
        "image": "ubuntu24", "ram": 1, "cpu": 1, "disk": 1, "days": 30,
        "owner_token": None,
    }


def test_mention_last_becomes_owner():
    parsed = parse_create_args(["ubuntu24", "1024", "2", "20", "30", "<@123456789012345678>"])
    assert parsed["owner_token"] == "123456789012345678"
    assert parsed["image"] == "ubuntu24"
    assert parsed["days"] == 30


def test_bangless_mention_and_bare_id():
    assert parse_create_args(["debian12", "<@!987654321098765432>"])["owner_token"] == "987654321098765432"
    assert parse_create_args(["debian12", "111222333444555666"])["owner_token"] == "111222333444555666"


def test_mention_only_creates_default_image_for_user():
    parsed = parse_create_args(["<@123456789012345678>"])
    assert parsed["owner_token"] == "123456789012345678"
    assert parsed["image"] is None


def test_short_numbers_are_not_user_ids():
    # 2-5 digit numbers are spec values, never owner IDs
    parsed = parse_create_args(["ubuntu24", "1024", "1", "10", "30"])
    assert parsed["days"] == 30
    assert parsed["owner_token"] is None


def test_double_mention_rejected():
    with pytest.raises(UserInputError):
        parse_create_args(["<@123456789012345678>", "<@987654321098765432>"])


def test_too_many_arguments_rejected():
    with pytest.raises(UserInputError):
        parse_create_args(["ubuntu24", "1", "1", "1", "30", "extra"])


def test_non_numeric_value_rejected():
    with pytest.raises(UserInputError):
        parse_create_args(["ubuntu24", "abc"])


def test_smart_ram_mb_gb_interpretation():
    assert smart_ram_mb(1) == 1024
    assert smart_ram_mb(2) == 2048
    assert smart_ram_mb(32) == 32768
    assert smart_ram_mb(None) is None


def test_smart_ram_mb_large_values_are_mb():
    assert smart_ram_mb(256) == 256
    assert smart_ram_mb(1024) == 1024
    assert smart_ram_mb(16384) == 16384


def test_clamp_clamps_instead_of_raising():
    assert clamp(1, 5, 200, "disk") == 5      # below minimum
    assert clamp(999, 1, 8, "cpu") == 8       # above maximum
    assert clamp(7, 1, 8, "cpu") == 7         # in range stays
    assert clamp(-3, 1, 365, "days") == 1     # negative days


def test_gb_ram_clamped_into_allowed_range():
    # a silly 0 GB -> 0 MB clamps to the 256 MB floor; 32 GB caps at 16 GB
    assert clamp(smart_ram_mb(0), 256, 16384, "ram") == 256
    assert clamp(smart_ram_mb(32), 256, 16384, "ram") == 16384
