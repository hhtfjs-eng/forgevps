"""Access control helpers: who may see or operate a VPS."""
from __future__ import annotations

from typing import Optional


async def is_admin(bot, user_id) -> bool:
    """Main admins from config plus admins added at runtime."""
    uid = str(user_id)
    if uid in set(bot.config.main_admin_ids):
        return True
    row = await bot.db.fetchone("SELECT user_id FROM admins WHERE user_id = ?", (uid,))
    return row is not None


async def can_manage_vps(bot, vps, user_id) -> bool:
    if vps is None:
        return False
    if str(vps.owner_id) == str(user_id):
        return True
    return await is_admin(bot, user_id)


async def node_row(bot, node_id: Optional[int] = 1):
    return await bot.db.fetchone("SELECT * FROM nodes WHERE id = ?", (node_id,))
