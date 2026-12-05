import asyncio
import random
import sqlite3
from unittest.mock import create_autospec

import pytest

from app.catalog import COUNTRIES, GOLD, TRINKETS
from app.models import Player
from app.repositories.database import SEASON_SECONDS, Database
from app.services.game import DRAW_COOLDOWN, Game, GameError, raid_chance, win_chance

CHAT = -100123
FIRST = Player(1, "Лега")
SECOND = Player(2, "Лутер")
THIRD = Player(3, "Друг")


async def seed(database: Database, player: Player, stock: dict[str, int]) -> None:
    async with database.write(CHAT) as chat:
        await chat.register(player)
        for code, count in stock.items():
            await chat.change(player.user_id, code, count)


def test_new_catalog_and_legacy_results_reset(tmp_path, monkeypatch) -> None:
    path = tmp_path / "bot.db"
    legacy = sqlite3.connect(path)
    legacy.executescript(
        """
        CREATE TABLE players (chat_id INTEGER, user_id INTEGER, loot INTEGER);
        INSERT INTO players VALUES (-100123, 1, 200);
        CREATE TABLE loot_events (chat_id INTEGER, user_id INTEGER, amount INTEGER);
        INSERT INTO loot_events VALUES (-100123, 1, 200);
        """
    )
    legacy.close()
    assert len(COUNTRIES) == 206
    assert COUNTRIES["RUS"].name == "Российская грязнулька"
    assert COUNTRIES["GRL"].name == "Гренландская грязнулька"
    assert GOLD not in COUNTRIES

    async def scenario() -> None:
        database = Database(str(path))
        await database.initialize()
        assert await database.inventory(CHAT, FIRST.user_id) == {}
        assert await database.top(CHAT) == ()

        now = 100_000
        monkeypatch.setattr("app.services.game.time", lambda: now)
        rng = create_autospec(random.Random, instance=True)
        rng.choice.return_value = "RUS"
        game = Game(database, rng)
        draws = await asyncio.gather(game.draw(CHAT, FIRST), game.draw(CHAT, FIRST))
        assert ("RUS", 1) in draws
        assert (None, DRAW_COOLDOWN) in draws
        assert await game.draw(CHAT + 1, FIRST) == ("RUS", 1)
        now += DRAW_COOLDOWN
        assert await game.draw(CHAT, FIRST) == ("RUS", 2)
        assert await database.inventory(CHAT, FIRST.user_id) == {"RUS": 2}

    asyncio.run(scenario())
    legacy = sqlite3.connect(path)
    assert legacy.execute("SELECT loot FROM players").fetchone() == (200,)
    legacy.close()


@pytest.mark.parametrize(
    ("rolls", "stolen", "losses"),
    [([0, 0.9], True, ()), ([0, 0], True, (GOLD,)), ([0.99], False, (GOLD,))],
)
def test_raid_outcomes(tmp_path, rolls, stolen, losses) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {GOLD: 1, "RUS": 1})
        await seed(database, SECOND, {"GRL": 1})
        rng = create_autospec(random.Random, instance=True)
        rng.random.side_effect = rolls
        rng.randint.return_value = 1
        rng.sample.return_value = [GOLD]
        game = Game(database, rng)

        result = await game.raid(CHAT, FIRST, SECOND.user_id, "GRL", (GOLD, "RUS"))
        assert (result.stolen, result.losses, result.chance) == (stolen, losses, 0.9)
        assert await database.inventory(CHAT, SECOND.user_id) == ({} if stolen else {"GRL": 1})
        stock = await database.inventory(CHAT, FIRST.user_id)
        assert (GOLD in stock) == (not losses)
        assert ("GRL" in stock) == stolen
        with pytest.raises(GameError):
            await game.raid(CHAT, FIRST, SECOND.user_id, "GRL", ("RUS", "RUS"))

    asyncio.run(scenario())


def test_chances_allow_upsets() -> None:
    assert raid_chance("NER", ("CHE", "CHE", "CHE")) == 0.8
    assert raid_chance("CHE", ("NER",)) >= 0.15
    assert win_chance(50, 0) == 0.85
    assert win_chance(0, 50) == 0.15
    assert win_chance(0, 0) == 0.5


def test_exchange_only_grants_missing_countries(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {"NER": 2, "CHE": 1})
        rng = create_autospec(random.Random, instance=True)
        rng.choice.side_effect = lambda entries: entries[0]
        rng.random.return_value = 0
        game = Game(database, rng)

        rewards = await game.exchange(CHAT, FIRST, ("NER", "NER"))
        assert len(set(rewards)) == 2
        assert set(rewards).isdisjoint({"NER", "CHE", GOLD})
        assert sum(TRINKETS[code].points for code in rewards) > TRINKETS["NER"].points
        assert await database.inventory(CHAT, FIRST.user_id) == {"CHE": 1, **dict.fromkeys(rewards, 1)}
        with pytest.raises(GameError):
            await game.exchange(CHAT, FIRST, ("NER", "NER"))

    asyncio.run(scenario())


def test_duel_random_fighters_exclude_stakes(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {"RUS": 1, "GRL": 1})
        await seed(database, SECOND, {"NER": 2})
        rng = create_autospec(random.Random, instance=True)
        rng.choices.side_effect = lambda codes, weights: [next(code for code, weight in zip(codes, weights) if weight)]
        rng.random.return_value = 0
        game = Game(database, rng)

        result = await game.duel(CHAT, FIRST, SECOND, ("GRL", "NER"))
        assert (result.winner_id, result.challenger_fighter, result.opponent_fighter) == (FIRST.user_id, "RUS", "NER")
        assert await database.inventory(CHAT, SECOND.user_id) == {}
        assert await database.inventory(CHAT, FIRST.user_id) == {"RUS": 1, "GRL": 1, "NER": 1}
        with pytest.raises(GameError):
            await game.duel(CHAT, FIRST, SECOND, ("GRL", "NER"))

    asyncio.run(scenario())


def test_season_ranks_live_countries_and_awards_gold_once(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        start = 100
        await database.set_active(CHAT, True, start)
        await seed(database, FIRST, {"RUS": 1, "GRL": 1})
        await seed(database, SECOND, {"CHE": 25})
        await seed(database, THIRD, {GOLD: 4, "NER": 1})
        due = start + SEASON_SECONDS

        await database.close_due_seasons(due - 1)
        assert await database.pending_seasons() == []
        await asyncio.gather(database.close_due_seasons(due), database.close_due_seasons(due))

        (result,) = await database.pending_seasons()
        assert [rank.name for rank in result.ranks] == [FIRST.display_name, SECOND.display_name, THIRD.display_name]
        assert [rank.countries for rank in result.ranks] == [2, 1, 1]
        assert (await database.inventory(CHAT, FIRST.user_id))[GOLD] == 1
        assert (await database.inventory(CHAT, SECOND.user_id))[GOLD] == 1
        assert (await database.inventory(CHAT, THIRD.user_id))[GOLD] == 4
        await database.mark_delivered(result)
        assert await database.pending_seasons() == []

    asyncio.run(scenario())
