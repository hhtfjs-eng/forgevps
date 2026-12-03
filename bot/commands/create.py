"""!create - deploy a new VPS (prefix-only, real timing, no fake success)."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from .common import UserInputError, clamp, send_error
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


class CreateCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="create")
    async def create(
        self,
        ctx,
        image_key: str = DEFAULT_IMAGE,
        ram_mb: int = 1024,
        cpu: int = 1,
        disk_gb: int = 10,
        days: int = None,
    ):
        """!create [os] [ram_mb] [cpu] [disk_gb] [days]"""
        config = self.bot.config

        if image_key.lower() in ("list", "ls", "images"):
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
        catalog = self.bot.catalog
        if not catalog.available():
            await catalog.refresh()
        if not catalog.is_available(image_key.lower()):
            await send_error(
                ctx,
                f"Image `{image_key}` could not be verified on this node.",
                "Run `!node` to see which images are verified and try again.",
            )
            return

        try:
            ram_mb = clamp(ram_mb, MIN_RAM_MB, MAX_RAM_MB, "ram_mb")
            cpu = clamp(cpu, MIN_CPU, MAX_CPU, "cpu")
            disk_gb = clamp(disk_gb, MIN_DISK_GB, MAX_DISK_GB, "disk_gb")
            days = clamp(
                days if days is not None else config.default_expiry_days,
                1, MAX_DAYS, "days",
            )
        except UserInputError as exc:
            await send_error(ctx, str(exc))
            return

        notice = await ctx.send(
            embed=discord.Embed(
                title="Forging your VPS...",
                description=f"{meta['label']} / {ram_mb}MB / {cpu} vCPU / {disk_gb}GB for {days} day(s)",
                color=0x7C3AED,
            )
        )
        try:
            async with ctx.typing():
                vps = await self.bot.deployer.create_vps(
                    ctx.author.id, image_key.lower(), ram_mb, cpu, disk_gb, days,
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
            embed=embeds.created_embed(vps, meta["label"], vps.deployment_ms or 0,
                                       "local", expires_text)
        )

        # DM the credentials immediately (never in a channel).
        try:
            await ctx.author.send(
                embed=embeds.credentials_embed(vps, vps.root_password or "", [], self._public_ip())
            )
        except discord.HTTPException:
            await ctx.send(
                embed=embeds.error_embed(
                    "Could not DM your credentials",
                    "Enable DMs from server members, then use `!password "
                    f"{vps.id}`.",
                )
            )

        # Background provisioning: SSH + tunnels (does not block creation).
        asyncio.create_task(self._post_provision(vps, ctx.author))

    async def _post_provision(self, vps, user) -> None:
        from ..integrations import provision_vps

        try:
            summary = await provision_vps(self.bot, vps)
        except Exception as exc:
            log.exception("Post provisioning failed for vps %s", vps.id)
            summary = {"ssh_ok": False, "ssh_error": str(exc)}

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
