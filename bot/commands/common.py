"""Shared helpers for prefix commands."""
from __future__ import annotations

import discord
from discord.ext import commands

from ..core.access import can_manage_vps, is_admin
from ..database.models import VPS


class UserInputError(commands.CommandError):
    pass


class VPSNotFoundError(commands.CommandError):
    pass


class NotAuthorizedError(commands.CommandError):
    pass


def clean_id(value: str) -> int:
    text = str(value).strip().lstrip("#").strip()
    if not text.isdigit():
        raise UserInputError(
            f"`{value}` is not a VPS number. Run `!list` to see your IDs."
        )
    return int(text)


async def get_vps(bot, vps_id: int) -> VPS:
    row = await bot.db.fetchone("SELECT * FROM vps WHERE id = ?", (vps_id,))
    if row is None:
        raise VPSNotFoundError(f"VPS #{vps_id} does not exist. Run `!list` to see your IDs.")
    return VPS.from_row(row)


async def get_manageable_vps(ctx, vps_id: int) -> VPS:
    """Fetch a VPS the invoker owns or is an admin for."""
    vps = await get_vps(ctx.bot, vps_id)
    if not await can_manage_vps(ctx.bot, vps, ctx.author.id):
        raise NotAuthorizedError("You can only manage your own VPS.")
    return vps


async def send_error(ctx, message: str, detail: str = "") -> None:
    embed = discord.Embed(title=message, color=0xEF4444)
    if detail:
        embed.description = f"```{detail[:1700]}```"
    await ctx.send(embed=embed)


def clamp(value: int, low: int, high: int, name: str = "") -> int:
    """Clamp a numeric argument into its allowed range.

    The applied value is always shown to the user before deployment, so an
    out-of-range request never aborts the command with a hard error.
    """
    return max(low, min(high, value))


def is_admin_sync(ctx) -> bool:
    """Fast check against configured main admins only."""
    return str(ctx.author.id) in set(ctx.bot.config.main_admin_ids)


async def admin_guard(ctx) -> bool:
    if await is_admin(ctx.bot, ctx.author.id):
        return True
    await send_error(ctx, "This command is restricted to ForgeVPS administrators.")
    return False
