from datetime import datetime, timezone

import aiosqlite

from app.models import ChatSettings, Player


class Database:
    """Small async repository layer; all records are scoped to a Telegram chat."""

    def __init__(self, path: str) -> None:
        self.path = path

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS chat_settings (
                    chat_id INTEGER PRIMARY KEY,
                    daily_enabled INTEGER NOT NULL DEFAULT 1,
                    daily_time TEXT NOT NULL DEFAULT '20:00'
                );
                CREATE TABLE IF NOT EXISTS players (
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    display_name TEXT NOT NULL,
                    username TEXT,
                    loot INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (chat_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS loot_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    amount INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS loot_events_chat_time
                    ON loot_events(chat_id, created_at);
                """
            )
            await db.commit()

    async def ensure_chat(self, chat_id: int, default_time: str) -> ChatSettings:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO chat_settings(chat_id, daily_time) VALUES (?, ?)",
                (chat_id, default_time),
            )
            await db.commit()
        return await self.get_chat_settings(chat_id, default_time)

    async def get_chat_settings(self, chat_id: int, default_time: str) -> ChatSettings:
        await self.ensure_chat_if_needed(chat_id, default_time)
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "SELECT chat_id, daily_enabled, daily_time FROM chat_settings WHERE chat_id = ?",
                (chat_id,),
            )
            row = await cursor.fetchone()
        return ChatSettings(row[0], bool(row[1]), row[2])

    async def ensure_chat_if_needed(self, chat_id: int, default_time: str) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO chat_settings(chat_id, daily_time) VALUES (?, ?)",
                (chat_id, default_time),
            )
            await db.commit()

    async def set_daily_time(self, chat_id: int, time: str, default_time: str) -> None:
        await self.ensure_chat_if_needed(chat_id, default_time)
        async with aiosqlite.connect(self.path) as db:
            await db.execute("UPDATE chat_settings SET daily_time = ? WHERE chat_id = ?", (time, chat_id))
            await db.commit()

    async def set_daily_enabled(self, chat_id: int, enabled: bool, default_time: str) -> None:
        await self.ensure_chat_if_needed(chat_id, default_time)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "UPDATE chat_settings SET daily_enabled = ? WHERE chat_id = ?",
                (int(enabled), chat_id),
            )
            await db.commit()

    async def list_daily_chats(self, time: str) -> list[int]:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "SELECT chat_id FROM chat_settings WHERE daily_enabled = 1 AND daily_time = ?", (time,)
            )
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def add_loot(
        self, chat_id: int, user_id: int, display_name: str, username: str | None, amount: int
    ) -> int:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO players(chat_id, user_id, display_name, username, loot)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, user_id) DO UPDATE SET
                    display_name=excluded.display_name,
                    username=excluded.username,
                    loot=players.loot + excluded.loot,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (chat_id, user_id, display_name, username, amount),
            )
            await db.execute(
                "INSERT INTO loot_events(chat_id, user_id, amount, created_at) VALUES (?, ?, ?, ?)",
                (chat_id, user_id, amount, datetime.now(timezone.utc).isoformat()),
            )
            cursor = await db.execute(
                "SELECT loot FROM players WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
            )
            row = await cursor.fetchone()
            await db.commit()
        return row[0]

    async def get_player(self, chat_id: int, user_id: int) -> Player | None:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "SELECT user_id, display_name, username, loot FROM players WHERE chat_id = ? AND user_id = ?",
                (chat_id, user_id),
            )
            row = await cursor.fetchone()
        return Player(*row) if row else None

    async def get_top(self, chat_id: int, limit: int = 10) -> list[Player]:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                """
                SELECT user_id, display_name, username, loot FROM players
                WHERE chat_id = ? ORDER BY loot DESC, updated_at ASC LIMIT ?
                """,
                (chat_id, limit),
            )
            rows = await cursor.fetchall()
        return [Player(*row) for row in rows]

    async def get_total_loot(self, chat_id: int) -> int:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute("SELECT COALESCE(SUM(loot), 0) FROM players WHERE chat_id = ?", (chat_id,))
            row = await cursor.fetchone()
        return int(row[0])

    async def get_loot_since(self, chat_id: int, since: datetime) -> int:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM loot_events WHERE chat_id = ? AND created_at >= ?",
                (chat_id, since.astimezone(timezone.utc).isoformat()),
            )
            row = await cursor.fetchone()
        return int(row[0])

    async def get_top_since(self, chat_id: int, since: datetime, limit: int = 1) -> list[Player]:
        """Top players in a period, preserving their latest visible name."""
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                """
                SELECT p.user_id, p.display_name, p.username, SUM(e.amount) AS loot
                FROM loot_events e JOIN players p ON p.chat_id = e.chat_id AND p.user_id = e.user_id
                WHERE e.chat_id = ? AND e.created_at >= ?
                GROUP BY p.user_id, p.display_name, p.username
                ORDER BY loot DESC, p.updated_at ASC LIMIT ?
                """,
                (chat_id, since.astimezone(timezone.utc).isoformat(), limit),
            )
            rows = await cursor.fetchall()
        return [Player(*row) for row in rows]
