import json
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, astuple
from itertools import groupby

import aiosqlite

from app.catalog import GOLD
from app.models import DailyGame, Player, Progress, Rank, Season
from app.repositories.sql import QUERIES, SCHEMA

SEASON_SECONDS = 3 * 24 * 60 * 60


class Database:
    def __init__(self, path: str) -> None:
        self.path = path

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.executescript(SCHEMA)

    @asynccontextmanager
    async def write(self, chat_id: int) -> AsyncIterator["ChatInventory"]:
        async with aiosqlite.connect(self.path, timeout=10) as db:
            await db.execute(QUERIES["begin_immediate"])
            yield ChatInventory(db, chat_id)
            await db.commit()

    async def set_active(self, chat_id: int, active: bool, now: int) -> None:
        async with self.write(chat_id) as chat:
            await chat.db.execute(
                QUERIES["set_active"],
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
                QUERIES["player"], (chat_id, user_id)
            )
        return Player(user_id, *rows[0]) if rows else None

    async def username_candidates(self, chat_id: int, username: str) -> list[Player]:
        async with aiosqlite.connect(self.path) as db:
            rows = await db.execute_fetchall(
                QUERIES["username_candidates"], (chat_id, username.casefold())
            )
        return [Player(*row) for row in rows]

    async def register_player(self, chat_id: int, player: Player) -> None:
        async with self.write(chat_id) as chat:
            await chat.register(player)

    async def top(self, chat_id: int) -> tuple[Rank, ...]:
        async with aiosqlite.connect(self.path) as db:
            return tuple(rank for _, rank in await ChatInventory(db, chat_id).ranking())

    async def close_due_seasons(self, now: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            due = await db.execute_fetchall(
                QUERIES["due_seasons"], (now,)
            )
        for (chat_id,) in due:
            async with self.write(chat_id) as chat:
                await chat.close_season_if_due(now)

    async def pending_seasons(self) -> list[Season]:
        async with aiosqlite.connect(self.path) as db:
            rows = await db.execute_fetchall(
                QUERIES["pending_seasons"]
            )
        return [
            Season(chat_id, ends_at, tuple(Rank(**rank) for rank in json.loads(ranks)))
            for chat_id, ends_at, ranks in rows
        ]

    async def mark_delivered(self, season: Season) -> None:
        async with self.write(season.chat_id) as chat:
            await chat.db.execute(
                QUERIES["mark_delivered"],
                (season.chat_id, season.ends_at),
            )

    async def grant_event_gifts(
        self, event_id: str, now: int, choose_gifts: Callable[[], tuple[str, ...]]
    ) -> None:
        async with aiosqlite.connect(self.path, timeout=10) as db:
            await db.execute(QUERIES["begin_immediate"])
            cursor = await db.execute(QUERIES["start_event"], (event_id, now))
            if cursor.rowcount == 0:
                return
            players = await db.execute_fetchall(QUERIES["active_event_players"])
            for chat_id, group in groupby(players, key=lambda row: row[0]):
                chat = ChatInventory(db, chat_id)
                await chat.close_season_if_due(now)
                recipients = 0
                for _, user_id in group:
                    for code, count in Counter(choose_gifts()).items():
                        await chat.change(user_id, code, count)
                    recipients += 1
                await db.execute(QUERIES["record_event_chat"], (event_id, chat_id, recipients))
            await db.commit()

    async def pending_event_chats(self, event_id: str) -> list[tuple[int, int]]:
        async with aiosqlite.connect(self.path) as db:
            return await db.execute_fetchall(QUERIES["pending_event_chats"], (event_id,))

    async def mark_event_delivered(self, event_id: str, chat_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["mark_event_delivered"], (event_id, chat_id))
            await db.commit()

    async def record_bot_message(self, chat_id: int, message_id: int, sent_at: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["record_bot_message"], (chat_id, message_id, sent_at))
            await db.commit()

    async def bot_messages_before(self, cutoff: int) -> list[tuple[int, int]]:
        async with aiosqlite.connect(self.path) as db:
            return await db.execute_fetchall(QUERIES["bot_messages_before"], (cutoff,))

    async def forget_bot_message(self, chat_id: int, message_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["forget_bot_message"], (chat_id, message_id))
            await db.commit()

    async def forget_expired_bot_messages(self, cutoff: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["forget_expired_bot_messages"], (cutoff,))
            await db.commit()

    async def record_loot_command(self, chat_id: int, message_id: int, sent_at: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["record_loot_command"], (chat_id, message_id, sent_at))
            await db.commit()

    async def loot_commands_before(self, cutoff: int) -> list[tuple[int, int]]:
        async with aiosqlite.connect(self.path) as db:
            return await db.execute_fetchall(QUERIES["loot_commands_before"], (cutoff,))

    async def forget_loot_command(self, chat_id: int, message_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["forget_loot_command"], (chat_id, message_id))
            await db.commit()

    async def forget_expired_loot_commands(self, cutoff: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(QUERIES["forget_expired_loot_commands"], (cutoff,))
            await db.commit()


class ChatInventory:
    def __init__(self, db: aiosqlite.Connection, chat_id: int) -> None:
        self.db = db
        self.chat_id = chat_id

    async def register(self, player: Player) -> None:
        await self.db.execute(
            QUERIES["register"],
            (self.chat_id, player.user_id, player.display_name),
        )
        if player.username is None:
            await self.db.execute(QUERIES["delete_username"], (self.chat_id, player.user_id))
        else:
            await self.db.execute(
                QUERIES["save_username"],
                (self.chat_id, player.user_id, player.username.casefold()),
            )

    async def inventory(self, user_id: int) -> dict[str, int]:
        return dict(await self.db.execute_fetchall(
            QUERIES["inventory"],
            (self.chat_id, user_id),
        ))

    async def progress(self, user_id: int) -> Progress:
        rows = await self.db.execute_fetchall(
            QUERIES["progress"],
            (self.chat_id, user_id),
        )
        return Progress(*rows[0]) if rows else Progress()

    async def save_progress(self, user_id: int, progress: Progress) -> None:
        await self.db.execute(
            QUERIES["save_progress"],
            (self.chat_id, user_id, *astuple(progress)),
        )

    async def daily(self, day: str) -> DailyGame:
        rows = await self.db.execute_fetchall(
            QUERIES["daily"],
            (self.chat_id, day),
        )
        if not rows:
            return DailyGame(0, None)
        raids, bank = rows[0]
        return DailyGame(raids, json.loads(bank) if bank is not None else None)

    async def save_daily(self, day: str, state: DailyGame) -> None:
        bank = json.dumps(state.bank) if state.bank is not None else None
        await self.db.execute(
            QUERIES["save_daily"],
            (self.chat_id, day, state.raids, bank),
        )

    async def change(self, user_id: int, code: str, amount: int) -> None:
        key = (self.chat_id, user_id, code)
        if amount > 0:
            await self.db.execute(
                QUERIES["add_inventory"],
                (*key, amount),
            )
        else:
            await self.db.execute(
                QUERIES["subtract_inventory"],
                (amount, *key),
            )
            await self.db.execute(
                QUERIES["delete_empty_inventory"],
                key,
            )

    async def begin_draw(self, player: Player, now: int, cooldown: int) -> int:
        await self.ensure_chat(now)
        await self.register(player)
        [(last_draw,)] = await self.db.execute_fetchall(
            QUERIES["last_draw"],
            (self.chat_id, player.user_id),
        )
        if last_draw is not None and last_draw + cooldown > now:
            return last_draw + cooldown - now
        await self.db.execute(
            QUERIES["update_last_draw"],
            (now, self.chat_id, player.user_id),
        )
        return 0

    async def ensure_chat(self, now: int) -> None:
        await self.db.execute(
            QUERIES["ensure_chat"],
            (self.chat_id, now + SEASON_SECONDS),
        )

    async def ranking(self) -> list[tuple[int, Rank]]:
        rows = await self.db.execute_fetchall(
            QUERIES["ranking"],
            (self.chat_id, GOLD),
        )
        return [(user_id, Rank(name, countries, copies)) for user_id, name, countries, copies in rows]

    async def close_season_if_due(self, now: int) -> None:
        rows = await self.db.execute_fetchall(
            QUERIES["next_season"],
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
            QUERIES["close_season"],
            (self.chat_id, ends_at, json.dumps([asdict(rank) for _, rank in ranking])),
        )
        await self.db.execute(
            QUERIES["schedule_next_season"],
            (ends_at + SEASON_SECONDS, self.chat_id),
        )
