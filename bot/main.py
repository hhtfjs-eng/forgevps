"""ForgeVPS entry point.

Prefix commands only - no slash commands, app commands or hybrid commands
are registered anywhere in this codebase.
"""
from __future__ import annotations

import asyncio
import logging
import sys

import discord
from discord.ext import commands

from . import APP_NAME, APP_VERSION
from .commands import setup_commands
from .commands.common import (
    NotAuthorizedError,
    UserInputError,
    VPSNotFoundError,
    send_error,  # noqa: F401  (re-exported for convenience)
)
from .config import APP_NAME as _APP, APP_VERSION as _VER, ConfigError, load_config
from .core.containers import BackendError, detect_backend
from .core.deployment import DeploymentService
from .core.expiration import ExpirationService
from .core.networking import detect_public_ip
from .core.resources import ImageCatalog
from .database import Database, apply_migrations
from .database.migrations import utcnow
from .integrations.ai_health import AIHealthAgent

log = logging.getLogger("forgevps")


class ForgeVPSBot(commands.Bot):
    def __init__(self, config):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(
            command_prefix=config.prefix,
            intents=intents,
            help_command=None,
            case_insensitive=True,
        )
        self.config = config
        self.version = APP_VERSION
        self.db: Database = None  # type: ignore[assignment]
        self.backend = None
        self.catalog = None
        self.deployer = None
        self.expiration = None
        self.ai = None
        self.public_ip = ""
        self._tasks: list = []

    async def setup_hook(self) -> None:
        # Database first: everything depends on it.
        self.db = Database(self.config.db_path)
        await self.db.connect()
        version = await apply_migrations(self.db)
        log.info("Database ready (schema v%s) at %s", version, self.config.db_path)

        await self.db.execute(
            "INSERT INTO nodes(id, name, backend, storage_pool, public_ip, created_at) "
            "VALUES(1, 'local', ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "backend = excluded.backend, storage_pool = excluded.storage_pool, "
            "public_ip = excluded.public_ip",
            (self.config.backend, self.config.storage_pool,
             self.config.server_ip, utcnow()),
        )

        # Local container backend (only node support).
        self.backend = await detect_backend(self.config.backend, self.config.storage_pool)
        self.catalog = ImageCatalog(self.backend)
        self.deployer = DeploymentService(self.db, self.backend, self.config, self.catalog)

        # Prefix commands.
        await setup_commands(self)

        # Background services.
        self.expiration = ExpirationService(self)
        self._tasks.append(asyncio.create_task(self.expiration.run(), name="expiration"))
        if self.config.ai_enabled:
            self.ai = AIHealthAgent(self.db, self.backend, self.config)
            self._tasks.append(asyncio.create_task(self.ai.run(), name="ai-health"))
        self._tasks.append(asyncio.create_task(self._verify_catalog(), name="catalog"))

        self.public_ip = await detect_public_ip(self.config.server_ip)
        log.info("Public IP for access links: %s", self.public_ip or "unknown")

    async def _verify_catalog(self) -> None:
        try:
            await self.catalog.refresh()
        except Exception:
            log.exception("Initial image catalog verification failed")

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.db is not None:
            await self.db.close()
        await super().close()

    async def on_command_error(self, ctx, error) -> None:
        if isinstance(error, commands.CommandNotFound):
            prefix = self.config.prefix
            await ctx.send(
                embed=discord.Embed(
                    description=f"Unknown command. Use `{prefix}help` to see all commands.",
                    color=0xF59E0B,
                )
            )
            return
        if isinstance(error, (UserInputError, VPSNotFoundError, NotAuthorizedError)):
            await ctx.send(
                embed=discord.Embed(
                    title=str(error),
                    color=0xEF4444,
                )
            )
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(
                embed=discord.Embed(
                    description=(
                        f"Missing argument `{error.param.name}`. "
                        f"Use `{self.config.prefix}help` for usage."
                    ),
                    color=0xF59E0B,
                )
            )
            return
        if isinstance(error, commands.BadArgument):
            await ctx.send(
                embed=discord.Embed(
                    description=f"Invalid argument: {error}", color=0xF59E0B
                )
            )
            return
        log.error("Unhandled command error", exc_info=error)
        await ctx.send(
            embed=discord.Embed(
                title="An unexpected error occurred",
                description=f"```{str(error)[:1500] or type(error).__name__}```",
                color=0xEF4444,
            )
        )

    async def on_ready(self) -> None:
        user = self.user
        log.info("%s v%s connected as %s (prefix '%s')",
                 _APP, _VER, user, self.config.prefix)


async def run() -> None:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"[ForgeVPS] configuration error: {exc}", file=sys.stderr)
        sys.exit(1)

    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # discord.py and our own modules log; keep noisy third-party logs calmer.
    logging.getLogger("discord.gateway").setLevel(logging.WARNING)
    logging.getLogger("discord.http").setLevel(logging.WARNING)

    bot = ForgeVPSBot(config)
    try:
        async with bot:
            await bot.start(config.token)
    except discord.LoginFailure:
        print(
            "[ForgeVPS] Discord rejected the token. "
            "Check DISCORD_TOKEN in the environment file.",
            file=sys.stderr,
        )
        sys.exit(1)
    except BackendError as exc:
        print(f"[ForgeVPS] container backend problem: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
