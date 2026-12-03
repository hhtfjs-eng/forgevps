"""Command package: registers every prefix command on the bot."""
from .admin import AdminCog
from .create import CreateCog
from .manage import ManageCog
from .ssh import SSHCog
from .utility import UtilityCog


async def setup_commands(bot) -> None:
    for cog_cls in (UtilityCog, CreateCog, ManageCog, SSHCog, AdminCog):
        await bot.add_cog(cog_cls(bot))
