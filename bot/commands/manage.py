"""VPS lifecycle commands: manage, list, info, start, stop, restart,
reinstall, delete, password."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from .common import (
    NotAuthorizedError,
    UserInputError,
    VPSNotFoundError,
    clean_id,
    get_manageable_vps,
    send_error,
)
from ..core.deployment import DeploymentError
from ..core.monitoring import collect_stats, format_stats_line
from ..core.networking import detect_public_ip
from ..core.timeutil import human_remaining
from ..ui import embeds
from ..ui.views import ManageView

log = logging.getLogger(__name__)


class ManageCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------- panels

    @commands.command(name="manage")
    async def manage(self, ctx, vps_id: str):
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return
        view = ManageView(self.bot, vps, ctx.author.id)
        embed = await view.render()
        message = await ctx.send(embed=embed, view=view)
        view.message = message

    @commands.command(name="list")
    async def list_vps(self, ctx):
        rows = await self.bot.db.fetchall(
            "SELECT * FROM vps WHERE owner_id = ? ORDER BY id", (str(ctx.author.id),)
        )
        await ctx.send(embed=embeds.list_embed(rows, str(ctx.author)))

    @commands.command(name="info")
    async def info(self, ctx, vps_id: str):
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return
        tunnels = await self.bot.db.fetchall(
            "SELECT * FROM tunnels WHERE vps_id = ? ORDER BY id", (vps.id,)
        )
        health = await self.bot.db.fetchone(
            "SELECT * FROM health_checks WHERE vps_id = ? ORDER BY id DESC LIMIT 1",
            (vps.id,),
        )
        public_ip = await detect_public_ip(self.bot.config.server_ip)
        expires = (
            f"{vps.expiration_at[:19].replace('T', ' ')} UTC "
            f"({human_remaining(vps.expiration_at)})"
            if vps.expiration_at else "unknown"
        )
        deployment = (
            f"{vps.deployment_ms / 1000:.2f}s" if vps.deployment_ms else "not recorded"
        )
        await ctx.send(
            embed=embeds.info_embed_vps(
                vps, "local", public_ip, tunnels, health, expires, deployment
            )
        )

    # ------------------------------------------------------------ lifecycle

    @commands.command(name="start")
    async def start(self, ctx, vps_id: str):
        await self._power(ctx, vps_id, "start")

    @commands.command(name="stop")
    async def stop(self, ctx, vps_id: str):
        await self._power(ctx, vps_id, "stop")

    @commands.command(name="restart")
    async def restart(self, ctx, vps_id: str):
        await self._power(ctx, vps_id, "restart")

    async def _power(self, ctx, vps_id: str, action: str) -> None:
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return
        async with ctx.typing():
            try:
                status = await self.bot.deployer.set_power(vps, action, ctx.author.id)
            except Exception as exc:
                await send_error(ctx, f"{action.capitalize()} failed", str(exc))
                return
        await ctx.send(
            embed=discord.Embed(
                description=f"VPS #{vps.id} `{vps.container_name}`: {action} done, now **{status}**.",
                color=0x22C55E,
            )
        )

    @commands.command(name="reinstall")
    async def reinstall(self, ctx, vps_id: str):
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return
        notice = await ctx.send(
            embed=discord.Embed(
                description=f"Reinstalling VPS #{vps.id} (`{vps.container_name}`) in the background...",
                color=0x7C3AED,
            )
        )

        async def _run():
            try:
                fresh = await self.bot.deployer.reinstall(vps, ctx.author.id)
                from ..integrations import provision_vps

                await provision_vps(self.bot, fresh)
                row = await self.bot.db.fetchone(
                    "SELECT root_password FROM vps WHERE id = ?", (fresh.id,)
                )
                tunnels = await self.bot.db.fetchall(
                    "SELECT * FROM tunnels WHERE vps_id = ?", (fresh.id,)
                )
                public_ip = await detect_public_ip(self.bot.config.server_ip)
                await ctx.author.send(
                    embed=embeds.credentials_embed(
                        fresh, row["root_password"] or "", tunnels, public_ip
                    )
                )
                await notice.edit(
                    embed=discord.Embed(
                        title=f"VPS #{vps.id} reinstalled",
                        description=(
                            "The container was rebuilt and a new root password "
                            "was sent to your DMs."
                        ),
                        color=0x22C55E,
                    )
                )
            except Exception as exc:
                await notice.edit(
                    embed=embeds.error_embed(f"Reinstall of VPS #{vps.id} failed", str(exc))
                )

        asyncio.create_task(_run())

    @commands.command(name="delete")
    async def delete(self, ctx, vps_id: str):
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return

        view = self._ConfirmDelete(ctx, vps, self.bot)
        await ctx.send(
            embed=discord.Embed(
                title=f"Delete VPS #{vps.id}?",
                description=(
                    f"This permanently deletes container `{vps.container_name}` and "
                    "all its data. Only the sender of this message can confirm."
                ),
                color=0xEF4444,
            ),
            view=view,
        )
        await view.wait()

    class _ConfirmDelete(discord.ui.View):
        def __init__(self, ctx, vps, bot, timeout=30):
            super().__init__(timeout=timeout)
            self.ctx = ctx
            self.vps = vps
            self.bot = bot

        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            if interaction.user.id != self.ctx.author.id:
                await interaction.response.send_message(
                    "Only the person who ran the command can confirm.", ephemeral=True
                )
                return False
            return True

        @discord.ui.button(label="Confirm delete", style=discord.ButtonStyle.danger, emoji="🗑️")
        async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.defer(ephemeral=True)
            try:
                await self.bot.deployer.delete_vps(self.vps, self.ctx.author.id)
            except Exception as exc:
                await interaction.followup.send(
                    embed=embeds.error_embed("Delete failed", str(exc)), ephemeral=True
                )
                return
            for item in self.children:
                item.disabled = True
            await interaction.message.edit(view=self)
            await self.ctx.send(
                embed=discord.Embed(
                    title=f"VPS #{self.vps.id} deleted",
                    description=f"Container `{self.vps.container_name}` was removed from the node.",
                    color=0x22C55E,
                )
            )
            self.stop()

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
            await interaction.response.defer(ephemeral=True)
            for item in self.children:
                item.disabled = True
            await interaction.message.edit(view=self)
            self.stop()

    @commands.command(name="password")
    async def password(self, ctx, vps_id: str):
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return
        if not vps.root_password:
            await send_error(ctx, "No password stored for this VPS.")
            return
        tunnels = await self.bot.db.fetchall(
            "SELECT * FROM tunnels WHERE vps_id = ?", (vps.id,)
        )
        public_ip = await detect_public_ip(self.bot.config.server_ip)
        try:
            await ctx.author.send(
                embed=embeds.credentials_embed(vps, vps.root_password, tunnels, public_ip)
            )
        except discord.HTTPException:
            await send_error(
                ctx, "Could not send a DM. Enable DMs from server members and retry."
            )
            return
        await ctx.message.add_reaction("📬")
