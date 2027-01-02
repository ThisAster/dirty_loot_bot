import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

from app.catalog import COUNTRIES, GOLD
from app.models import Player
from app.repositories.database import SEASON_SECONDS, Database
from app.services.new_year import NEW_YEAR_EVENT, NEW_YEAR_GIFT_SIZE, NEW_YEAR_GREETING, send_new_year_gifts

NOW = 1_798_500_000


async def seed(database: Database) -> None:
    await database.initialize()
    for chat_id, active, players in [(-10, True, (1, 2)), (-20, True, (1,)), (-30, False, (3,))]:
        await database.set_active(chat_id, active, NOW)
        for user_id in players:
            await database.register_player(chat_id, Player(user_id, f"Player {user_id}"))
    async with database.write(-10) as chat:
        await chat.change(1, "RUS", 2)


def test_gifts_are_atomic_and_once_per_database_even_with_concurrent_runs(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await seed(database)
        choose_gifts = Mock(return_value=("RUS",) * NEW_YEAR_GIFT_SIZE)
        await asyncio.gather(*(
            database.grant_event_gifts(NEW_YEAR_EVENT, NOW, choose_gifts) for _ in range(2)
        ))

        assert choose_gifts.call_count == 3
        assert await database.inventory(-10, 1) == {"RUS": 12}
        assert await database.inventory(-10, 2) == {"RUS": 10}
        assert await database.inventory(-20, 1) == {"RUS": 10}
        assert await database.inventory(-30, 3) == {}
        assert await database.pending_event_chats(NEW_YEAR_EVENT) == [(-20, 1), (-10, 2)]

        reopened = Database(database.path)
        await reopened.initialize()
        await reopened.register_player(-10, Player(4, "New player"))
        await reopened.set_active(-30, True, NOW)
        await reopened.grant_event_gifts(NEW_YEAR_EVENT, NOW, choose_gifts)
        assert choose_gifts.call_count == 3
        assert await reopened.inventory(-10, 4) == {}
        assert await reopened.inventory(-30, 3) == {}

    asyncio.run(scenario())


def test_failed_distribution_rolls_back_gifts_and_event_marker(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await seed(database)
        choose_gifts = Mock(side_effect=[("RUS",) * 10, RuntimeError("distribution failed")])
        with pytest.raises(RuntimeError, match="distribution failed"):
            await database.grant_event_gifts(NEW_YEAR_EVENT, NOW, choose_gifts)

        assert await database.inventory(-20, 1) == {}
        assert await database.inventory(-10, 1) == {"RUS": 2}
        assert await database.pending_event_chats(NEW_YEAR_EVENT) == []
        await database.grant_event_gifts(NEW_YEAR_EVENT, NOW, lambda: ("CHE",) * 10)
        assert await database.inventory(-20, 1) == {"CHE": 10}
        assert await database.inventory(-10, 1) == {"RUS": 2, "CHE": 10}

    asyncio.run(scenario())


def test_event_closes_overdue_season_before_gifts_change_ranking(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await database.set_active(-10, True, NOW - SEASON_SECONDS)
        await database.register_player(-10, Player(1, "Player"))
        async with database.write(-10) as chat:
            await chat.change(1, "RUS", 2)
        await database.grant_event_gifts(NEW_YEAR_EVENT, NOW, lambda: ("CHE",) * 10)

        [season] = await database.pending_seasons()
        assert season.ranks[0].copies == 2
        assert await database.inventory(-10, 1) == {"RUS": 2, GOLD: 1, "CHE": 10}

    asyncio.run(scenario())


def test_greeting_retries_without_duplicating_gifts_or_successful_messages(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await seed(database)
        monkeypatch.setattr("app.services.new_year.time", lambda: NOW)
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("offline"), None, None]))
        await send_new_year_gifts(bot, database)
        assert await database.pending_event_chats(NEW_YEAR_EVENT) == [(-20, 1)]
        inventories = {(chat, user): await database.inventory(chat, user) for chat, user in [(-10, 1), (-10, 2), (-20, 1)]}
        for (chat, user), stock in inventories.items():
            assert sum(stock.values()) == NEW_YEAR_GIFT_SIZE + (2 if (chat, user) == (-10, 1) else 0)
            assert set(stock) <= COUNTRIES.keys()

        await send_new_year_gifts(bot, Database(database.path))
        await send_new_year_gifts(bot, database)
        assert bot.send_message.await_args_list == [
            call(-20, NEW_YEAR_GREETING), call(-10, NEW_YEAR_GREETING), call(-20, NEW_YEAR_GREETING),
        ]
        assert await database.pending_event_chats(NEW_YEAR_EVENT) == []
        for (chat, user), stock in inventories.items():
            assert await database.inventory(chat, user) == stock
        assert "2027" in NEW_YEAR_GREETING
        assert "/stats" in NEW_YEAR_GREETING

    asyncio.run(scenario())


def test_forbidden_chat_keeps_gifts_and_stops_retries(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await seed(database)
        monkeypatch.setattr("app.services.new_year.time", lambda: NOW)
        error = TelegramForbiddenError(method=SendMessage(chat_id=-20, text="test"), message="bot was kicked")
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=[error, None]))
        await send_new_year_gifts(bot, database)
        await send_new_year_gifts(bot, database)
        assert bot.send_message.await_count == 2
        assert sum((await database.inventory(-20, 1)).values()) == NEW_YEAR_GIFT_SIZE
        assert await database.pending_event_chats(NEW_YEAR_EVENT) == []

    asyncio.run(scenario())
