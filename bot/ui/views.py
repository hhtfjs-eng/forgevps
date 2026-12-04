"""Interactive manage panel view with per-callback permission checks."""
from __future__ import annotations

import asyncio
import logging
from typing import List, Optional

import discord

from ..core.access import is_admin, node_row
from ..core.monitoring import StatsError, collect_stats, format_stats_line
from ..core.timeutil import human_remaining
from . import embeds
from .buttons import ALL_MANAGE_BUTTONS, ConfirmDeleteView

log = logging.getLogger(__name__)


class ManageView(discord.ui.View):
    """Control panel attached to a `!manage` message."""

    def __init__(self, bot, vps, requester_id, timeout: float = 600):
        super().__init__(timeout=timeout)
        self.bot = bot
        self.vps = vps
        self.requester_id = int(requester_id)
        self.message: Optional[discord.Message] = None
        self._finalized = False
        for button_cls in ALL_MANAGE_BUTTONS:
            self.add_item(button_cls())

    # ------------------------------------------------------ permission gate

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Runs before EVERY button callback (requirement: per-callback auth)."""
        if await is_admin(self.bot, interaction.user.id):
            return True
        if str(interaction.user.id) == str(self.vps.owner_id):
            return True
        await interaction.response.send_message(
            "This VPS belongs to someone else. You can only manage your own VPS.",
            ephemeral=True,
        )
        return False

    async def on_timeout(self) -> None:
        if self._finalized or self.message is None:
            return
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    # ----------------------------------------------------------- data glue

    async def _reload(self) -> bool:
        row = await self.bot.db.fetchone("SELECT * FROM vps WHERE id = ?", (self.vps.id,))
        if row is None:
            return False
        from ..database.models import VPS

        self.vps = VPS.from_row(row)
        return True

    async def _tunnels(self) -> List[dict]:
        return await self.bot.db.fetchall(
            "SELECT * FROM tunnels WHERE vps_id = ? ORDER BY id", (self.vps.id,)
        )

    async def _latest_health(self) -> Optional[dict]:
        return await self.bot.db.fetchone(
            "SELECT * FROM health_checks WHERE vps_id = ? ORDER BY id DESC LIMIT 1",
            (self.vps.id,),
        )

    async def _usage(self):
        try:
            stats = await collect_stats(self.bot.backend, self.vps)
            return format_stats_line(stats), ""
        except StatsError as exc:
            return None, str(exc)
        except Exception as exc:
            return None, str(exc)

    def _public_ip(self) -> str:
        return getattr(self.bot, "public_ip", "") or self.bot.config.server_ip

    def _node_name(self) -> str:
        return "local"

    async def render(self) -> discord.Embed:
        await self._reload()
        usage, usage_error = await self._usage()
        tunnels = await self._tunnels()
        health = await self._latest_health()
        expires = f"{self.vps.expiration_at[:19].replace('T', ' ') if self.vps.expiration_at else 'unknown'} UTC ({human_remaining(self.vps.expiration_at)})"
        return embeds.manage_embed(
            self.vps, self._node_name(), self._public_ip(), usage, usage_error,
            tunnels, health, expires,
        )

    async def _edit_panel(self, interaction: discord.Interaction, embed: discord.Embed) -> None:
        if self.message is not None:
            try:
                await self.message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass
        else:
            await interaction.followup.send(embed=embed, ephemeral=True)

    async def _ack(self, interaction: discord.Interaction, text: str,
                   color: int = embeds.OK) -> None:
        await interaction.followup.send(
            embed=discord.Embed(description=text, color=color), ephemeral=True
        )

    async def _ack_error(self, interaction: discord.Interaction, text: str) -> None:
        await self._ack(interaction, text, embeds.ERR)

    # ------------------------------------------------------------- actions

    async def do_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            embed = await self.render()
            await self._edit_panel(interaction, embed)
            await self._ack(interaction, "Panel refreshed with fresh measurements.")
        except Exception as exc:
            await self._ack_error(interaction, f"Refresh failed: {exc}")

    async def do_power(self, interaction: discord.Interaction, action: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            status = await self.bot.deployer.set_power(self.vps, action, interaction.user.id)
        except Exception as exc:
            await self._ack_error(interaction, f"{action.capitalize()} failed: {exc}")
            return
        await self._ack(interaction, f"VPS #{self.vps.id}: `{action}` done, state now **{status}**.")
        try:
            embed = await self.render()
            await self._edit_panel(interaction, embed)
        except Exception:
            pass

    async def do_stats(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self._reload()
            stats = await collect_stats(self.bot.backend, self.vps)
        except Exception as exc:
            await self._ack_error(interaction, f"Stats unavailable: {exc}")
            return
        await interaction.followup.send(
            embed=embeds.stats_embed(self.vps, stats, self._node_name()), ephemeral=True
        )

    async def do_password(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._reload()
        if not self.vps.root_password:
            await self._ack_error(interaction, "No password stored for this VPS.")
            return
        tunnels = await self._tunnels()
        try:
            await interaction.user.send(
                embed=embeds.credentials_embed(
                    self.vps, self.vps.root_password, tunnels, self._public_ip()
                )
            )
        except discord.HTTPException as exc:
            await self._ack_error(
                interaction, f"Could not send a DM ({exc}). Enable DMs from server members."
            )
            return
        await self._ack(interaction, "Password sent to your DMs.")

    async def do_ssh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._reload()
        tunnels = await self._tunnels()
        lines = embeds.access_lines(self.vps, tunnels, self._public_ip())
        await self._ack(interaction, "\n".join(lines))

    async def do_sshx(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._reload()
        row = await self.bot.db.fetchone(
            "SELECT * FROM tunnels WHERE vps_id = ? AND kind = 'sshx'", (self.vps.id,)
        )
        if row and row["status"] == "active" and row["url"]:
            await self._ack(interaction, f"SSHX session: {row['url']}")
            return
        await self._ack(
            interaction, "Starting a new SSHX session (usually 10-25s, up to 60s)..."
        )
        try:
            from ..core.resources import family_for
            from ..integrations import sshx as sshx_mod

            family = family_for(self.vps.os)
            url = await sshx_mod.start_sshx(
                self.bot.backend, self.vps.container_name, family
            )
            await self._upsert_tunnel("sshx", url=url)
        except Exception as exc:
            await self._ack_error(interaction, f"SSHX failed: {exc}")
            return
        await self._ack(interaction, f"SSHX ready: {url}")

    async def do_tunnel(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._reload()
        await self._ack(interaction, "Restarting the Pinggy tunnel (10-30s)...")
        try:
            from ..integrations import pinggy as pinggy_mod
            from ..core.resources import family_for

            family = family_for(self.vps.os)
            host, port = await pinggy_mod.start_pinggy(
                self.bot.backend, self.vps.container_name, family
            )
            await self._upsert_tunnel(
                "pinggy", url=f"tcp://{host}:{port}", host=host, port=port
            )
        except Exception as exc:
            await self._upsert_tunnel("pinggy", url="", host="", port=None, status="failed")
            await self._ack_error(interaction, f"Pinggy tunnel failed: {exc}")
            return
        await self._ack(interaction, f"Tunnel active: `ssh root@{host} -p {port}`")

    async def do_health(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._reload()
        agent = getattr(self.bot, "ai", None)
        if agent is None:
            await self._ack(interaction, "AI health agent is disabled in the configuration.")
            return
        result = await agent.probe_now(self.vps)
        latest = await self._latest_health()
        await interaction.followup.send(
            embed=embeds.health_embed(self.vps, result, latest), ephemeral=True
        )

    async def do_reinstall(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self._reload()
        vps = self.vps
        await self._ack(interaction, f"Reinstalling VPS #{vps.id} in background...")

        async def _run():
            try:
                fresh = await self.bot.deployer.reinstall(vps, interaction.user.id)
                self.vps = fresh
                from ..integrations import provision_vps

                await provision_vps(self.bot, fresh)
                row = await self.bot.db.fetchone(
                    "SELECT root_password FROM vps WHERE id = ?", (fresh.id,)
                )
                tunnels = await self._tunnels()
                try:
                    user = await self.bot.fetch_user(int(fresh.owner_id))
                    if user and row and row["root_password"]:
                        await user.send(
                            embed=embeds.credentials_embed(
                                fresh, row["root_password"], tunnels, self._public_ip()
                            )
                        )
                except discord.HTTPException:
                    pass
            except Exception as exc:
                log.exception("Reinstall of vps %s failed", vps.id)
                try:
                    user = await self.bot.fetch_user(int(vps.owner_id))
                    if user:
                        await user.send(
                            embed=embeds.error_embed(
                                f"Reinstall of VPS #{vps.id} failed", str(exc)
                            )
                        )
                except Exception:
                    pass

        asyncio.create_task(_run())

    async def do_delete(self, interaction: discord.Interaction) -> None:
        confirm = ConfirmDeleteView(self.vps.id, self.requester_id)
        await interaction.response.send_message(
            embed=discord.Embed(
                title=f"Delete VPS #{self.vps.id}?",
                description=(
                    f"This permanently deletes container `{self.vps.container_name}` "
                    "and all its data. This cannot be undone."
                ),
                color=embeds.ERR,
            ),
            view=confirm,
            ephemeral=True,
        )
        await confirm.wait()
        if not confirm.confirmed:
            return
        vps = self.vps
        try:
            await self.bot.deployer.delete_vps(vps, interaction.user.id)
        except Exception as exc:
            await interaction.followup.send(
                embed=embeds.error_embed("Delete failed", str(exc)), ephemeral=True
            )
            return
        self._finalized = True
        for item in self.children:
            item.disabled = True
        done = discord.Embed(
            title=f"VPS #{vps.id} deleted",
            description=f"Container `{vps.container_name}` was removed from the node.",
            color=embeds.OK,
        )
        if self.message is not None:
            try:
                await self.message.edit(embed=done, view=self)
            except discord.HTTPException:
                pass

    async def _upsert_tunnel(self, kind: str, url: str = "", host: str = "",
                             port=None, status: str = "active") -> None:
        from ..core.timeutil import utcnow_iso

        now = utcnow_iso()
        existing = await self.bot.db.fetchone(
            "SELECT id FROM tunnels WHERE vps_id = ? AND kind = ?", (self.vps.id, kind)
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
                (self.vps.id, kind, url, host, port, status, now, now),
            )
