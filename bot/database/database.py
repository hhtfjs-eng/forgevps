"""Async SQLite access layer with WAL, a serialized write lock and backups."""
from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from pathlib import Path
from typing import Any, Iterable, List, Optional

import aiosqlite


class Database:
    """Thin asyncio wrapper around a single SQLite connection."""

    def __init__(self, path: str):
        self.path = str(path)
        self._conn: Optional[aiosqlite.Connection] = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path, timeout=30)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=30000")
        await self._conn.commit()

    def _require(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() was not called")
        return self._conn

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> aiosqlite.Cursor:
        async with self._lock:
            conn = self._require()
            cur = await conn.execute(sql, tuple(params))
            await conn.commit()
            return cur

    async def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> aiosqlite.Cursor:
        async with self._lock:
            conn = self._require()
            cur = await conn.executemany(sql, [tuple(row) for row in rows])
            await conn.commit()
            return cur

    async def executescript(self, script: str) -> None:
        async with self._lock:
            conn = self._require()
            await conn.executescript(script)
            await conn.commit()

    async def fetchone(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict]:
        async with self._lock:
            conn = self._require()
            cur = await conn.execute(sql, tuple(params))
            row = await cur.fetchone()
            await cur.close()
            return dict(row) if row is not None else None

    async def fetchall(self, sql: str, params: Iterable[Any] = ()) -> List[dict]:
        async with self._lock:
            conn = self._require()
            cur = await conn.execute(sql, tuple(params))
            rows = await cur.fetchall()
            await cur.close()
            return [dict(row) for row in rows]

    @contextlib.asynccontextmanager
    async def transaction(self):
        async with self._lock:
            conn = self._require()
            try:
                await conn.execute("BEGIN")
                yield conn
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def backup(self, destination: str) -> Path:
        """Take a consistent online backup with SQLite's backup API."""
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        async with self._lock:
            source = sqlite3.connect(self.path)
            try:
                target = sqlite3.connect(destination)
                try:
                    source.backup(target)
                finally:
                    target.close()
            finally:
                source.close()
        return Path(destination)
