"""Manage panel buttons - fixed 4-row layout.

Row 1: Reinstall | Start | Stop | Restart | Stats
Row 2: Password
Row 3: SSH | SSHX | Tunnel
Row 4: AI Health | Delete VPS | Refresh

Every button delegates to :class:`~forgevps.bot.ui.views.ManageView`,
which enforces the permission gate before doing anything.
"""
from __future__ import annotations

import discord


class ReinstallButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="Reinstall", emoji="🔄", row=0)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_reinstall(interaction)


class StartButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.success, label="Start", emoji="▶️", row=0)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_power(interaction, "start")


class StopButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="Stop", emoji="⏸️", row=0)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_power(interaction, "stop")


class RestartButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="Restart", emoji="🔁", row=0)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_power(interaction, "restart")


class StatsButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.primary, label="Stats", emoji="📊", row=0)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_stats(interaction)


class PasswordButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.primary, label="Password", emoji="🔑", row=1)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_password(interaction)


class SSHButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="SSH", emoji="🔐", row=2)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_ssh(interaction)


class SSHXButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="SSHX", emoji="🌐", row=2)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_sshx(interaction)


class TunnelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="Tunnel", emoji="🔄", row=2)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_tunnel(interaction)


class HealthButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.primary, label="AI Health", emoji="🩺", row=3)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_health(interaction)


class DeleteButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.danger, label="Delete VPS", emoji="🗑️", row=3)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_delete(interaction)


class RefreshButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.secondary, label="Refresh", emoji="🔄", row=3)

    async def callback(self, interaction: discord.Interaction):
        await self.view.do_refresh(interaction)


class ConfirmDeleteView(discord.ui.View):
    """Ephemeral confirmation for the destructive delete action."""

    def __init__(self, vps_id: int, requester_id: int, timeout: float = 30):
        super().__init__(timeout=timeout)
        self.vps_id = vps_id
        self.requester_id = int(requester_id)
        self.confirmed = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Only the person who opened this panel can confirm.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Confirm delete", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirmed = True
        await interaction.response.defer(ephemeral=True)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirmed = False
        await interaction.response.defer(ephemeral=True)
        self.stop()


ALL_MANAGE_BUTTONS = (
    ReinstallButton, StartButton, StopButton, RestartButton, StatsButton,
    PasswordButton,
    SSHButton, SSHXButton, TunnelButton,
    HealthButton, DeleteButton, RefreshButton,
)
