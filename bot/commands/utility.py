"""Information commands: help, status, node, stats, health."""
from __future__ import annotations

import time

import discord
from discord.ext import commands

from .common import UserInputError, clean_id, get_manageable_vps, send_error
from ..core.monitoring import StatsError, collect_stats
from ..core.networking import detect_public_ip
from ..core.resources import host_load, host_memory
from ..core.access import node_row
from ..core.timeutil import human_remaining
from ..ui import embeds


class UtilityCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="help")
    async def help_command(self, ctx):
        await ctx.send(embed=embeds.help_embed(self.bot.config.prefix))

    @commands.command(name="status")
    async def status(self, ctx):
        counts = await self._counts()
        latency = self.bot.latency * 1000 if self.bot.latency else 0.0
        await ctx.send(
            embed=embeds.status_embed(
                f"{self.bot.backend.binary} (pool: {self.bot.backend.storage_pool})",
                self.bot.backend.storage_pool,
                self.bot.config.db_path,
                self.bot.version,
                counts,
                latency,
            )
        )

    @commands.command(name="node")
    async def node(self, ctx):
        catalog = self.bot.catalog
        if not catalog.available():
            await catalog.refresh()
        mem = host_memory()
        load = await host_load()
        storage = await self.bot.backend.storage_resources(self.bot.backend.storage_pool)
        rows = await self.bot.db.fetchall("SELECT status, suspended FROM vps")
        counts = {
            "total": len(rows),
            "running": sum(
                1 for r in rows if r["status"] == "running" and not r["suspended"]
            ),
        }
        await ctx.send(
            embed=embeds.node_embed(
                self.bot.backend.binary,
                self.bot.backend.storage_pool,
                mem,
                load,
                storage,
                catalog,
                counts,
            )
        )
        await ctx.send(
            embed=embeds.catalog_embed(
                catalog,
                self.bot.config.prefix,
                self.bot.backend.binary,
                self.bot.backend.storage_pool,
            )
        )

    @commands.command(name="stats")
    async def stats(self, ctx, vps_id: str = None):
        from ..database.models import VPS

        if vps_id is None:
            row = await self.bot.db.fetchone(
                "SELECT * FROM vps WHERE owner_id = ? ORDER BY id LIMIT 1",
                (str(ctx.author.id),),
            )
            if row is None:
                await send_error(ctx, "You do not own a VPS yet. Create one with `!create`.")
                return
            vps = VPS.from_row(row)
        else:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        async with ctx.typing():
            try:
                data = await collect_stats(self.bot.backend, vps)
            except StatsError as exc:
                await send_error(ctx, "Live statistics unavailable", str(exc))
                return
        await ctx.send(embed=embeds.stats_embed(vps, data, "local"))

    @commands.command(name="health")
    async def health(self, ctx, vps_id: str = None):
        if vps_id is None:
            rows = await self.bot.db.fetchall(
                "SELECT * FROM vps WHERE owner_id = ? ORDER BY id", (str(ctx.author.id),)
            )
            if not rows:
                await send_error(ctx, "You do not own a VPS yet. Create one with `!create`.")
                return
            lines = []
            for row in rows:
                latest = await self.bot.db.fetchone(
                    "SELECT * FROM health_checks WHERE vps_id = ? ORDER BY id DESC LIMIT 1",
                    (row["id"],),
                )
                state = latest["status"] if latest else "no data"
                when = str(latest["created_at"])[:19].replace("T", " ") if latest else "-"
                lines.append(
                    f"**#{row['id']}** `{row['container_name']}` - {state} (at {when} UTC)"
                )
            embed = discord.Embed(
                title="AI health summary", description="\n".join(lines), color=0x38BDF8
            )
            await ctx.send(embed=embed)
            return

        vps = await get_manageable_vps(ctx, clean_id(vps_id))
        agent = getattr(self.bot, "ai", None)
        if agent is None:
            await send_error(ctx, "AI health agent is disabled in the configuration.")
            return
        async with ctx.typing():
            result = await agent.probe_now(vps)
            latest = await self.bot.db.fetchone(
                "SELECT * FROM health_checks WHERE vps_id = ? ORDER BY id DESC LIMIT 1",
                (vps.id,),
            )
        await ctx.send(embed=embeds.health_embed(vps, result, latest))

    async def _counts(self) -> dict:
        rows = await self.bot.db.fetchall("SELECT status, suspended FROM vps")
        return {
            "total": len(rows),
            "running": sum(
                1 for r in rows if r["status"] == "running" and not r["suspended"]
            ),
        }
