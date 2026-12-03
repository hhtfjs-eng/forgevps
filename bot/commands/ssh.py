"""!ssh - SSH access info and tunnel management for a VPS."""
from __future__ import annotations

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
from ..core.networking import detect_public_ip
from ..core.resources import family_for
from ..integrations import pinggy as pinggy_mod
from ..integrations import sshx as sshx_mod
from ..ui import embeds


class SSHCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="ssh")
    async def ssh(self, ctx, vps_id: str, action: str = "info"):
        """!ssh <id> [info|tunnel|sshx]"""
        try:
            vps = await get_manageable_vps(ctx, clean_id(vps_id))
        except (UserInputError, VPSNotFoundError, NotAuthorizedError) as exc:
            await send_error(ctx, str(exc))
            return

        action = action.lower()
        if action == "info":
            tunnels = await self.bot.db.fetchall(
                "SELECT * FROM tunnels WHERE vps_id = ? ORDER BY id", (vps.id,)
            )
            public_ip = await detect_public_ip(self.bot.config.server_ip)
            lines = embeds.access_lines(vps, tunnels, public_ip)
            ssh_state = "ready" if vps.ssh_ready else "still provisioning (try again soon)"
            await ctx.send(
                embed=discord.Embed(
                    title=f"SSH access - VPS #{vps.id}",
                    description="\n".join(lines),
                    color=0x38BDF8,
                ).add_field(name="SSH server", value=ssh_state, inline=False)
            )
            return

        if action == "tunnel":
            async with ctx.typing():
                try:
                    family = family_for(vps.os)
                    host, port = await pinggy_mod.start_pinggy(
                        self.bot.backend, vps.container_name, family
                    )
                except Exception as exc:
                    await send_error(ctx, "Pinggy tunnel failed", str(exc))
                    return
                await self._upsert_tunnel(vps.id, "pinggy",
                                          url=f"tcp://{host}:{port}", host=host, port=port)
            await ctx.send(
                embed=discord.Embed(
                    title=f"Pinggy tunnel - VPS #{vps.id}",
                    description=f"Connect with:\n```ssh root@{host} -p {port}```",
                    color=0x22C55E,
                )
            )
            return

        if action == "sshx":
            row = await self.bot.db.fetchone(
                "SELECT * FROM tunnels WHERE vps_id = ? AND kind = 'sshx'", (vps.id,)
            )
            if row and row["status"] == "active" and row["url"]:
                await ctx.send(
                    embed=discord.Embed(
                        title=f"SSHX terminal - VPS #{vps.id}",
                        description=row["url"],
                        color=0x22C55E,
                    )
                )
                return
            async with ctx.typing():
                try:
                    url = await sshx_mod.start_sshx(self.bot.backend, vps.container_name)
                except Exception as exc:
                    await send_error(ctx, "SSHX failed", str(exc))
                    return
                await self._upsert_tunnel(vps.id, "sshx", url=url)
            await ctx.send(
                embed=discord.Embed(
                    title=f"SSHX terminal - VPS #{vps.id}",
                    description=url,
                    color=0x22C55E,
                )
            )
            return

        await send_error(ctx, f"Unknown action `{action}`.", "Use info, tunnel or sshx.")

    async def _upsert_tunnel(self, vps_id: int, kind: str, url: str = "",
                             host: str = "", port=None, status: str = "active") -> None:
        from ..core.timeutil import utcnow_iso

        now = utcnow_iso()
        existing = await self.bot.db.fetchone(
            "SELECT id FROM tunnels WHERE vps_id = ? AND kind = ?", (vps_id, kind)
        )
        if existing:
            await self.bot.db.execute(
                "UPDATE tunnels SET url = ?, host = ?, port = ?, status = ?, updated_at = ? "
                "WHERE id = ?",
                (url, host, port, status, now, existing["id"]),
            )
        else:
            await self.bot.db.execute(
                "INSERT INTO tunnels(vps_id, kind, url, host, port, status, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (vps_id, kind, url, host, port, status, now, now),
            )
