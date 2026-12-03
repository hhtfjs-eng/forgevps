"""Administrator commands: !admin <sub> ..."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from .common import UserInputError, admin_guard, clamp, clean_id, get_vps, send_error
from ..core.deployment import DeploymentError
from ..core.resources import host_load, host_memory
from ..core.timeutil import utcnow, utcnow_iso
from ..ui import embeds

log = logging.getLogger(__name__)


class AdminCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="admin")
    async def admin(self, ctx, sub: str = None, *args):
        if not await admin_guard(ctx):
            return
        if sub is None:
            await ctx.send(embed=embeds.help_embed(self.bot.config.prefix))
            return
        handler = getattr(self, f"admin_{sub}", None)
        if handler is None:
            await send_error(
                ctx,
                f"Unknown admin subcommand `{sub}`.",
                "add/remove/list/renew/start/stop/restart/reinstall/delete/backup/cleanup/node/version",
            )
            return
        await handler(ctx, *args)

    # ------------------------------------------------------------ admins

    async def admin_add(self, ctx, member: discord.Member = None):
        if member is None:
            await send_error(ctx, "Mention a user: `!admin add @user`.")
            return
        uid = str(member.id)
        if uid in set(self.bot.config.main_admin_ids):
            await send_error(ctx, f"{member.display_name} is already a main admin (config).")
            return
        await self.bot.db.execute(
            "INSERT INTO admins(user_id, added_by, added_at) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (uid, str(ctx.author.id), utcnow_iso()),
        )
        await self._audit(ctx, "admin.add", f"user:{uid}")
        await ctx.send(embed=discord.Embed(
            description=f"{member.mention} is now a ForgeVPS admin.", color=0x22C55E))

    async def admin_remove(self, ctx, member: discord.Member = None):
        if member is None:
            await send_error(ctx, "Mention a user: `!admin remove @user`.")
            return
        uid = str(member.id)
        if uid in set(self.bot.config.main_admin_ids):
            await send_error(ctx, "Main admins from the configuration cannot be removed here.")
            return
        cur = await self.bot.db.execute("DELETE FROM admins WHERE user_id = ?", (uid,))
        removed = cur.rowcount > 0
        await self._audit(ctx, "admin.remove", f"user:{uid}")
        if removed:
            await ctx.send(embed=discord.Embed(
                description=f"{member.mention} is no longer a ForgeVPS admin.", color=0x22C55E))
        else:
            await send_error(ctx, "That user was not an admin.")

    async def admin_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT * FROM admins ORDER BY user_id")
        lines = [f"<@{r['user_id']}> ({r['user_id']})" for r in rows]
        main = ", ".join(f"<@{uid}>" for uid in self.bot.config.main_admin_ids)
        embed = discord.Embed(
            title="ForgeVPS admins",
            description=(f"**Main (config):** {main or 'none'}\n\n"
                         + ("\n".join(lines) if lines else "No additional admins.")),
            color=0x7C3AED,
        )
        await ctx.send(embed=embed)

    # ------------------------------------------------------------ lifecycle

    async def admin_renew(self, ctx, vps_id: str = None, days: str = None):
        if vps_id is None or days is None or not days.isdigit():
            await send_error(ctx, "Usage: `!admin renew <id> <days>`.")
            return
        vps = await get_vps(self.bot, clean_id(vps_id))
        add_days = clamp(int(days), 1, 365, "days")
        base = utcnow()
        if vps.expiration_at:
            try:
                current = datetime.fromisoformat(str(vps.expiration_at))
                if current > base:
                    base = current
            except ValueError:
                pass
        new_exp = (base + timedelta(days=add_days)).isoformat()
        await self.bot.db.execute(
            "UPDATE vps SET expiration_at = ?, suspended = 0 WHERE id = ?",
            (new_exp, vps.id),
        )
        if vps.suspended:
            try:
                await self.bot.backend.start(vps.container_name)
                await self.bot.db.execute(
                    "UPDATE vps SET status = 'running', last_error = NULL WHERE id = ?",
                    (vps.id,),
                )
            except Exception as exc:
                log.warning("Renew: starting %s failed: %s", vps.container_name, exc)
        await self._audit(ctx, "vps.renew", f"vps:{vps.id}", f"+{add_days}d")
        await ctx.send(embed=embeds.renew_embed(vps, new_exp))

    async def admin_stop(self, ctx, vps_id: str = None):
        await self._admin_power(ctx, vps_id, "stop")

    async def admin_start(self, ctx, vps_id: str = None):
        await self._admin_power(ctx, vps_id, "start")

    async def admin_restart(self, ctx, vps_id: str = None):
        await self._admin_power(ctx, vps_id, "restart")

    async def _admin_power(self, ctx, vps_id, action):
        if vps_id is None:
            await send_error(ctx, f"Usage: `!admin {action} <id>`.")
            return
        vps = await get_vps(self.bot, clean_id(vps_id))
        try:
            status = await self.bot.deployer.set_power(vps, action, ctx.author.id)
        except Exception as exc:
            await send_error(ctx, f"{action.capitalize()} failed", str(exc))
            return
        await ctx.send(embed=discord.Embed(
            description=f"VPS #{vps.id}: {action} done, now **{status}**.", color=0x22C55E))

    async def admin_reinstall(self, ctx, vps_id: str = None):
        if vps_id is None:
            await send_error(ctx, "Usage: `!admin reinstall <id>`.")
            return
        vps = await get_vps(self.bot, clean_id(vps_id))
        try:
            fresh = await self.bot.deployer.reinstall(vps, ctx.author.id)
        except DeploymentError as exc:
            await send_error(ctx, "Reinstall failed", str(exc))
            return
        await self._audit(ctx, "vps.reinstall", f"vps:{vps.id}")
        await ctx.send(embed=discord.Embed(
            description=(
                f"VPS #{fresh.id} reinstalled in {fresh.deployment_ms/1000:.2f}s. "
                "A new password was generated; the owner should use `!password`."
            ),
            color=0x22C55E,
        ))

    async def admin_delete(self, ctx, vps_id: str = None):
        if vps_id is None:
            await send_error(ctx, "Usage: `!admin delete <id>`.")
            return
        vps = await get_vps(self.bot, clean_id(vps_id))
        try:
            await self.bot.deployer.delete_vps(vps, ctx.author.id)
        except Exception as exc:
            await send_error(ctx, "Delete failed", str(exc))
            return
        await ctx.send(embed=discord.Embed(
            description=f"VPS #{vps.id} (`{vps.container_name}`) deleted.", color=0x22C55E))

    # ------------------------------------------------------------ operations

    async def admin_backup(self, ctx):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = f"{self.bot.config.data_dir}/backups/forgevps-{stamp}.db"
        started = time.perf_counter()
        await self.bot.db.backup(path)
        took = (time.perf_counter() - started) * 1000
        await self._audit(ctx, "db.backup", path)
        await ctx.send(embed=discord.Embed(
            title="Backup complete",
            description=f"`{path}` ({took:.0f} ms)",
            color=0x22C55E,
        ))

    async def admin_cleanup(self, ctx):
        expiration = self.bot.expiration
        suspended = await expiration.scan_once()
        purged = await expiration.purge_once()
        await ctx.send(embed=discord.Embed(
            title="Manual cleanup finished",
            description=f"Suspended: {', '.join(map(str, suspended)) or 'none'}\n"
                        f"Purged: {', '.join(map(str, purged)) or 'none'}",
            color=0x38BDF8,
        ))

    async def admin_node(self, ctx):
        mem = host_memory()
        load = await host_load()
        storage = await self.bot.backend.storage_resources(self.bot.backend.storage_pool)
        rows = await self.bot.db.fetchall("SELECT status, suspended FROM vps")
        counts = {
            "total": len(rows),
            "running": sum(1 for r in rows if r["status"] == "running" and not r["suspended"]),
        }
        await ctx.send(embed=embeds.node_embed(
            self.bot.backend.binary, self.bot.backend.storage_pool, mem, load,
            storage, self.bot.catalog, counts,
        ))

    async def admin_version(self, ctx):
        await ctx.send(embed=discord.Embed(
            description=f"ForgeVPS v{self.bot.version}", color=0x7C3AED))

    async def _audit(self, ctx, action: str, target: str, details: str = "") -> None:
        await self.bot.db.execute(
            "INSERT INTO audit_logs(actor_id, action, target, details, created_at) "
            "VALUES(?,?,?,?,?)",
            (str(ctx.author.id), action, target, details[:500], utcnow_iso()),
        )
