"""!create - deploy a new VPS (prefix-only, real timing, no fake success).

Usage:
    !create [os] [ram] [cpu] [disk_gb] [days] [@user]

- RAM numbers <= 32 are read as GB (``1`` -> 1024 MB); larger ones are MB.
- Out-of-range values are clamped; the applied spec is shown before deploy.
- ``@user`` (admins only) makes that user the owner; without it the VPS
  belongs to the invoker. Credentials are always DM'd to the owner only.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Dict, List, Optional

import discord
from discord.ext import commands

from .common import UserInputError, clamp, send_error
from ..core.access import is_admin
from ..core.resources import (
    DEFAULT_IMAGE,
    MAX_CPU,
    MAX_DAYS,
    MAX_DISK_GB,
    MAX_RAM_MB,
    MIN_CPU,
    MIN_DISK_GB,
    MIN_RAM_MB,
    CapacityError,
    image_meta,
)
from ..core.deployment import DeploymentError
from ..ui import embeds

log = logging.getLogger(__name__)

# Discord mentions: <@123456789012345678> or <@!123456789012345678>
_MENTION_RE = re.compile(r"^<@!?(\d{15,22})>$")

# Positional index (1-based after the image) -> human name for error text.
_ARG_NAMES = {1: "ram", 2: "cpu", 3: "disk", 4: "days"}


def parse_create_args(args) -> Dict[str, Optional[object]]:
    """Split raw ``!create`` arguments.

    The optional last argument may be a Discord mention ``<@123...>`` or a
    bare 15-22 digit user ID marking the future owner of the VPS.

    Returns a dict with keys: image, ram, cpu, disk, days, owner_token.
    Raises UserInputError on malformed input.
    """
    tokens = [str(a).strip() for a in args if str(a).strip()]
    owner_token: Optional[str] = None
    rest: List[str] = []
    for text in tokens:
        match = _MENTION_RE.match(text)
        if match:
            if owner_token is not None:
                raise UserInputError("Mention only one @user.")
            owner_token = match.group(1)
            continue
        if text.isdigit() and 15 <= len(text) <= 22:
            # Discord snowflake IDs are 15-22 digits - never a ram/cpu/disk/days value.
            if owner_token is not None:
                raise UserInputError("Mention only one @user.")
            owner_token = text
            continue
        rest.append(text)
    if len(rest) > 5:
        raise UserInputError(
            "Too many arguments. Usage: `!create [os] [ram] [cpu] [disk] [days] [@user]`"
        )
    values: List[Optional[object]] = [None] * 5
    for index, text in enumerate(rest):
        if index == 0:
            values[0] = text
            continue
        try:
            values[index] = int(text)
        except ValueError:
            raise UserInputError(
                f"The {_ARG_NAMES[index]} value must be a number (got {text!r})."
            )
    return {
        "image": values[0],
        "ram": values[1],
        "cpu": values[2],
        "disk": values[3],
        "days": values[4],
        "owner_token": owner_token,
    }


def smart_ram_mb(value: Optional[int]) -> Optional[int]:
    """Interpret small RAM numbers as GB (``1`` -> 1024 MB), larger as MB."""
    if value is None:
        return None
    return value * 1024 if value <= 32 else value


class CreateCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="create")
    async def create(self, ctx, *args):
        """!create [os] [ram] [cpu] [disk_gb] [days] [@user]"""
        config = self.bot.config
        try:
            parsed = parse_create_args(args)
        except UserInputError as exc:
            await send_error(ctx, str(exc))
            return

        image_key = str(parsed["image"] or DEFAULT_IMAGE).strip().lower()

        if image_key in ("list", "ls", "images"):
            catalog = self.bot.catalog
            if not catalog.available():
                await catalog.refresh()
            await ctx.send(
                embed=embeds.catalog_embed(
                    catalog, config.prefix, self.bot.backend.binary,
                    self.bot.backend.storage_pool,
                )
            )
            return

        meta = image_meta(image_key)
        if meta is None:
            from ..core.resources import SUPPORTED_IMAGES

            await send_error(
                ctx,
                f"Unknown image `{image_key}`.",
                "Available keys: " + ", ".join(sorted(SUPPORTED_IMAGES)),
            )
            return

        # Who will own the VPS? Default: the invoker. @user: admins only.
        owner_is_other = parsed["owner_token"] is not None
        if owner_is_other and not await is_admin(self.bot, ctx.author.id):
            await send_error(
                ctx,
                "Only ForgeVPS admins can create a VPS for another user.",
                f"Without @user the VPS is created for you: `{config.prefix}create {image_key}`",
            )
            return

        try:
            ram_mb = smart_ram_mb(parsed["ram"])  # type: ignore[arg-type]
            ram_mb = clamp(
                ram_mb if ram_mb is not None else 1024,
                MIN_RAM_MB, MAX_RAM_MB, "ram",
            )
            cpu = clamp(
                parsed["cpu"] if parsed["cpu"] is not None else 1,  # type: ignore[arg-type]
                MIN_CPU, MAX_CPU, "cpu",
            )
            disk_gb = clamp(
                parsed["disk"] if parsed["disk"] is not None else 10,  # type: ignore[arg-type]
                MIN_DISK_GB, MAX_DISK_GB, "disk",
            )
            days = clamp(
                parsed["days"] if parsed["days"] is not None else config.default_expiry_days,  # type: ignore[arg-type]
                1, MAX_DAYS, "days",
            )
        except UserInputError as exc:
            await send_error(ctx, str(exc))
            return

        catalog = self.bot.catalog
        if not catalog.available():
            await catalog.refresh()
        if not catalog.is_available(image_key):
            await send_error(
                ctx,
                f"Image `{image_key}` could not be verified on this node.",
                "Run `!node` to see which images are verified and try again.",
            )
            return

        # Resolve the owner user object early so credentials reach the right DM.
        target = ctx.author
        if owner_is_other:
            owner_id = int(str(parsed["owner_token"]))  # type: ignore[arg-type]
            target = ctx.guild.get_member(owner_id) if ctx.guild else None
            if target is None:
                try:
                    target = await self.bot.fetch_user(owner_id)
                except discord.HTTPException:
                    target = None
            if target is None:
                await send_error(
                    ctx,
                    f"Could not resolve <@{owner_id}?>.",
                    "Mention a real user, e.g. `!create ubuntu24 1 1 1 30 @user`.",
                )
                return

        spec = (
            f"{meta['label']} / {ram_mb}MB RAM / {cpu} vCPU / {disk_gb}GB disk "
            f"/ {days} day(s)"
        )
        owner_line = f"\nOwner: {target.mention}" if owner_is_other else ""
        notice = await ctx.send(
            embed=discord.Embed(
                title="Forging your VPS...",
                description=spec + owner_line,
                color=0x7C3AED,
            )
        )
        try:
            async with ctx.typing():
                vps = await self.bot.deployer.create_vps(
                    str(target.id), image_key, ram_mb, cpu, disk_gb, days,
                    actor_id=ctx.author.id,
                )
        except CapacityError as exc:
            await notice.edit(embed=embeds.error_embed("Not enough capacity", str(exc)))
            return
        except DeploymentError as exc:
            await notice.edit(embed=embeds.error_embed("Deployment failed", str(exc)))
            return

        expires_text = (
            f"{vps.expiration_at[:19].replace('T', ' ')} UTC" if vps.expiration_at else "unknown"
        )
        await notice.edit(
            embed=embeds.created_embed(
                vps, meta["label"], vps.deployment_ms or 0, "local", expires_text,
                owner_mention=target.mention if owner_is_other else "",
            )
        )

        # DM the credentials to the OWNER (never posted in a channel).
        try:
            await target.send(
                embed=embeds.credentials_embed(vps, vps.root_password or "", [], self._public_ip())
            )
        except discord.HTTPException:
            await ctx.send(
                embed=embeds.error_embed(
                    "Could not DM the credentials",
                    f"The owner should enable DMs from server members, then use "
                    f"`{config.prefix}password {vps.id}`.",
                )
            )

        # Background provisioning: SSH + tunnels (does not block creation).
        asyncio.create_task(self._post_provision(vps, target))

    async def _post_provision(self, vps, user) -> None:
        from ..integrations import provision_vps

        try:
            summary = await provision_vps(self.bot, vps)
        except Exception as exc:
            log.exception("Post provisioning failed for vps %s", vps.id)
            summary = {"ssh_ok": False, "ssh_error": str(exc)}

        if user is None:
            return

        lines = []
        if summary.get("ssh_ok"):
            lines.append("SSH server installed and verified.")
        else:
            lines.append(f"SSH setup failed: `{summary.get('ssh_error', 'unknown')[:200]}`")
        if summary.get("pinggy"):
            pg = summary["pinggy"]
            lines.append(f"Pinggy tunnel: `ssh root@{pg['host']} -p {pg['port']}`")
        elif summary.get("pinggy_error"):
            lines.append(f"Pinggy tunnel failed: `{summary['pinggy_error'][:200]}`")
        if summary.get("sshx"):
            lines.append(f"SSHX terminal: {summary['sshx']}")
        elif summary.get("sshx_error"):
            lines.append(f"SSHX failed: `{summary['sshx_error'][:200]}`")
        if summary.get("cloudflare"):
            lines.append(f"Cloudflare: {summary['cloudflare']}")
        elif summary.get("cloudflare_error"):
            lines.append(f"Cloudflare failed: `{summary['cloudflare_error'][:200]}`")

        try:
            await user.send(
                embed=discord.Embed(
                    title=f"VPS #{vps.id} setup finished",
                    description="\n".join(lines),
                    color=0x22C55E if summary.get("ssh_ok") else 0xF59E0B,
                )
            )
        except discord.HTTPException:
            pass

    def _public_ip(self) -> str:
        return getattr(self.bot, "public_ip", "") or self.bot.config.server_ip
