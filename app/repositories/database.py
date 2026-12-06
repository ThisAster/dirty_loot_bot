import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, astuple

import aiosqlite

from app.catalog import GOLD
from app.models import DailyGame, Player, Progress, Rank, Season

SEASON_SECONDS = 3 * 24 * 60 * 60


class Database:
    def __init__(self, path: str) -> None:
        self.path = path

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS game_chats (
                    chat_id INTEGER PRIMARY KEY,
                    next_season_at INTEGER NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS game_players (
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    display_name TEXT NOT NULL,
                    last_draw_at INTEGER,
                    PRIMARY KEY (chat_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS game_inventory (
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    code TEXT NOT NULL,
                    quantity INTEGER NOT NULL CHECK (quantity >= 0),
                    PRIMARY KEY (chat_id, user_id, code)
                );
                CREATE TABLE IF NOT EXISTS game_seasons (
                    chat_id INTEGER NOT NULL,
                    ends_at INTEGER NOT NULL,
                    ranks TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (chat_id, ends_at)
                );
                CREATE TABLE IF NOT EXISTS game_progress (
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    attempts INTEGER NOT NULL CHECK (attempts BETWEEN 0 AND 5),
                    refill_at INTEGER NOT NULL,
                    theft_streak INTEGER NOT NULL,
                    last_theft INTEGER NOT NULL,
                    aggressor_until INTEGER NOT NULL,
                    casino_streak INTEGER NOT NULL,
                    casino_ready_at INTEGER NOT NULL,
                    ludik_until INTEGER NOT NULL,
                    PRIMARY KEY (chat_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS game_daily (
                    chat_id INTEGER PRIMARY KEY,
                    day TEXT NOT NULL,
                    raids INTEGER NOT NULL,
                    bank TEXT
                );
                """
            )

    @asynccontextmanager
    async def write(self, chat_id: int) -> AsyncIterator["ChatInventory"]:
        async with aiosqlite.connect(self.path, timeout=10) as db:
            await db.execute("BEGIN IMMEDIATE")
            yield ChatInventory(db, chat_id)
            await db.commit()

    async def set_active(self, chat_id: int, active: bool, now: int) -> None:
        async with self.write(chat_id) as chat:
            await chat.db.execute(
                """
                INSERT INTO game_chats(chat_id, next_season_at, active) VALUES (?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET active = excluded.active
                """,
                (chat_id, now + SEASON_SECONDS, active),
            )

    async def inventory(self, chat_id: int, user_id: int) -> dict[str, int]:
        async with aiosqlite.connect(self.path) as db:
            return await ChatInventory(db, chat_id).inventory(user_id)

    async def progress(self, chat_id: int, user_id: int) -> Progress:
        async with aiosqlite.connect(self.path) as db:
            return await ChatInventory(db, chat_id).progress(user_id)

    async def daily(self, chat_id: int, day: str) -> DailyGame:
        async with aiosqlite.connect(self.path) as db:
            return await ChatInventory(db, chat_id).daily(day)

    async def player(self, chat_id: int, user_id: int) -> Player | None:
        async with aiosqlite.connect(self.path) as db:
            rows = await db.execute_fetchall(
                "SELECT display_name FROM game_players WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
            )
        return Player(user_id, rows[0][0]) if rows else None

    async def top(self, chat_id: int) -> tuple[Rank, ...]:
        async with aiosqlite.connect(self.path) as db:
            return tuple(rank for _, rank in await ChatInventory(db, chat_id).ranking())

    async def close_due_seasons(self, now: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            due = await db.execute_fetchall(
                "SELECT chat_id FROM game_chats WHERE active = 1 AND next_season_at <= ?", (now,)
            )
        for (chat_id,) in due:
            async with self.write(chat_id) as chat:
                await chat.close_season_if_due(now)

    async def pending_seasons(self) -> list[Season]:
        async with aiosqlite.connect(self.path) as db:
            rows = await db.execute_fetchall(
                """
                SELECT s.chat_id, s.ends_at, s.ranks
                FROM game_seasons s JOIN game_chats c USING (chat_id)
                WHERE s.delivered = 0 AND c.active = 1
                ORDER BY s.ends_at
                """
            )
        return [
            Season(chat_id, ends_at, tuple(Rank(**rank) for rank in json.loads(ranks)))
            for chat_id, ends_at, ranks in rows
        ]

    async def mark_delivered(self, season: Season) -> None:
        async with self.write(season.chat_id) as chat:
            await chat.db.execute(
                "UPDATE game_seasons SET delivered = 1 WHERE chat_id = ? AND ends_at = ?",
                (season.chat_id, season.ends_at),
            )


class ChatInventory:
    def __init__(self, db: aiosqlite.Connection, chat_id: int) -> None:
        self.db = db
        self.chat_id = chat_id

    async def register(self, player: Player) -> None:
        await self.db.execute(
            """
            INSERT INTO game_players(chat_id, user_id, display_name) VALUES (?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET display_name = excluded.display_name
            """,
            (self.chat_id, player.user_id, player.display_name),
        )

    async def inventory(self, user_id: int) -> dict[str, int]:
        return dict(await self.db.execute_fetchall(
            "SELECT code, quantity FROM game_inventory WHERE chat_id = ? AND user_id = ?",
            (self.chat_id, user_id),
        ))

    async def progress(self, user_id: int) -> Progress:
        rows = await self.db.execute_fetchall(
            """
            SELECT attempts, refill_at, theft_streak, last_theft, aggressor_until, casino_streak,
                   casino_ready_at, ludik_until
            FROM game_progress WHERE chat_id = ? AND user_id = ?
            """,
            (self.chat_id, user_id),
        )
        return Progress(*rows[0]) if rows else Progress()

    async def save_progress(self, user_id: int, progress: Progress) -> None:
        await self.db.execute(
            """
            INSERT INTO game_progress (
                chat_id, user_id, attempts, refill_at, theft_streak, last_theft, aggressor_until, casino_streak,
                casino_ready_at, ludik_until
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                attempts = excluded.attempts, refill_at = excluded.refill_at, theft_streak = excluded.theft_streak,
                last_theft = excluded.last_theft, aggressor_until = excluded.aggressor_until,
                casino_streak = excluded.casino_streak, casino_ready_at = excluded.casino_ready_at,
                ludik_until = excluded.ludik_until
            """,
            (self.chat_id, user_id, *astuple(progress)),
        )

    async def daily(self, day: str) -> DailyGame:
        rows = await self.db.execute_fetchall(
            "SELECT raids, bank FROM game_daily WHERE chat_id = ? AND day = ?",
            (self.chat_id, day),
        )
        if not rows:
            return DailyGame(0, None)
        raids, bank = rows[0]
        return DailyGame(raids, json.loads(bank) if bank is not None else None)

    async def save_daily(self, day: str, state: DailyGame) -> None:
        bank = json.dumps(state.bank) if state.bank is not None else None
        await self.db.execute(
            """
            INSERT INTO game_daily(chat_id, day, raids, bank) VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET day = excluded.day, raids = excluded.raids, bank = excluded.bank
            """,
            (self.chat_id, day, state.raids, bank),
        )

    async def change(self, user_id: int, code: str, amount: int) -> None:
        key = (self.chat_id, user_id, code)
        if amount > 0:
            await self.db.execute(
                """
                INSERT INTO game_inventory(chat_id, user_id, code, quantity) VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id, user_id, code) DO UPDATE SET quantity = quantity + excluded.quantity
                """,
                (*key, amount),
            )
        else:
            await self.db.execute(
                "UPDATE game_inventory SET quantity = quantity + ? WHERE chat_id = ? AND user_id = ? AND code = ?",
                (amount, *key),
            )
            await self.db.execute(
                "DELETE FROM game_inventory WHERE chat_id = ? AND user_id = ? AND code = ? AND quantity = 0",
                key,
            )

    async def begin_draw(self, player: Player, now: int, cooldown: int) -> int:
        await self.ensure_chat(now)
        await self.register(player)
        [(last_draw,)] = await self.db.execute_fetchall(
            "SELECT last_draw_at FROM game_players WHERE chat_id = ? AND user_id = ?",
            (self.chat_id, player.user_id),
        )
        if last_draw is not None and last_draw + cooldown > now:
            return last_draw + cooldown - now
        await self.db.execute(
            "UPDATE game_players SET last_draw_at = ? WHERE chat_id = ? AND user_id = ?",
            (now, self.chat_id, player.user_id),
        )
        return 0

    async def ensure_chat(self, now: int) -> None:
        await self.db.execute(
            "INSERT OR IGNORE INTO game_chats(chat_id, next_season_at) VALUES (?, ?)",
            (self.chat_id, now + SEASON_SECONDS),
        )

    async def ranking(self) -> list[tuple[int, Rank]]:
        rows = await self.db.execute_fetchall(
            """
            SELECT p.user_id, p.display_name, COUNT(*), SUM(i.quantity)
            FROM game_players p JOIN game_inventory i USING (chat_id, user_id)
            WHERE p.chat_id = ? AND i.code != ?
            GROUP BY p.user_id, p.display_name
            ORDER BY COUNT(*) DESC, SUM(i.quantity) DESC, p.user_id ASC
            LIMIT 10
            """,
            (self.chat_id, GOLD),
        )
        return [(user_id, Rank(name, countries, copies)) for user_id, name, countries, copies in rows]

    async def close_season_if_due(self, now: int) -> None:
        rows = await self.db.execute_fetchall(
            "SELECT next_season_at FROM game_chats WHERE chat_id = ? AND active = 1",
            (self.chat_id,),
        )
        if not rows or rows[0][0] > now:
            return
        (scheduled_end,) = rows[0]
        ends_at = now - (now - scheduled_end) % SEASON_SECONDS
        ranking = await self.ranking()
        for user_id, _ in ranking[:2]:
            await self.change(user_id, GOLD, 1)
        await self.db.execute(
            "INSERT INTO game_seasons(chat_id, ends_at, ranks) VALUES (?, ?, ?)",
            (self.chat_id, ends_at, json.dumps([asdict(rank) for _, rank in ranking])),
        )
        await self.db.execute(
            "UPDATE game_chats SET next_season_at = ? WHERE chat_id = ?",
            (ends_at + SEASON_SECONDS, self.chat_id),
        )
