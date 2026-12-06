import asyncio
import random
import sqlite3
from datetime import datetime
from unittest.mock import create_autospec

import pytest

from app.catalog import COUNTRIES, GOLD
from app.mechanics import AGGRESSOR_DECAY, CASINO_COOLDOWN, MOSCOW, RAID_LOCATIONS, REMOVAL_POINTS, THEFT_REFILL, game_day
from app.models import Attempts, CasinoOutcome, DailyGame, Modifier, Player
from app.repositories.database import SEASON_SECONDS, Database
from app.services.game import DRAW_COOLDOWN, Game, GameError, theft_chance, win_chance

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
    ("rolls", "stolen", "losses", "captured"),
    [
        ([0, 0.95], True, (GOLD,), ()),
        ([0, 0.20], True, (GOLD, "RUS"), ()),
        ([0.99, 0.99], False, (GOLD,), ()),
        ([0.99, 0.05], False, (GOLD,), ("RUS",)),
    ],
)
def test_theft_outcomes_and_certain_gold_loss(tmp_path, rolls, stolen, losses, captured) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {GOLD: 1, "RUS": 1})
        await seed(database, SECOND, {"GRL": 1})
        rng = create_autospec(random.Random, instance=True)
        rng.random.side_effect = rolls
        rng.randint.return_value = 1
        rng.sample.side_effect = lambda entries, count: entries[:count]
        game = Game(database, rng)

        result = await game.steal(CHAT, FIRST, SECOND.user_id, "GRL", (GOLD, "RUS"))
        assert (result.stolen, result.losses, result.captured, result.chance) == (stolen, losses, captured, 0.9)
        victim_stock = {} if stolen else {"GRL": 1}
        if captured:
            victim_stock["RUS"] = 1
        assert await database.inventory(CHAT, SECOND.user_id) == victim_stock
        stock = await database.inventory(CHAT, FIRST.user_id)
        assert GOLD not in stock
        assert ("RUS" in stock) == ("RUS" not in losses + captured)
        assert ("GRL" in stock) == stolen
        with pytest.raises(GameError):
            await game.steal(CHAT, FIRST, SECOND.user_id, "GRL", ("RUS", "RUS"))
        assert (await game.player_status(CHAT, FIRST.user_id))[0].remaining == 4

    asyncio.run(scenario())


def test_chances_allow_upsets() -> None:
    assert theft_chance("NER", ("CHE", "CHE", "CHE")) == 0.8
    assert theft_chance("CHE", ("NER",)) >= 0.15
    assert win_chance(50, 0) == 0.85
    assert win_chance(0, 50) == 0.15
    assert win_chance(0, 0) == 0.5


@pytest.mark.parametrize(("aggressor", "deaths", "returns"), [(False, 75, 15), (True, 78, 12)])
def test_failed_theft_returns_more_often_than_it_captures(aggressor, deaths, returns) -> None:
    rng = create_autospec(random.Random, instance=True)
    rng.random.side_effect = [(percent + 0.5) / 100 for percent in range(100)]
    rng.randint.return_value = 1
    rng.sample.return_value = ["RUS"]
    game = Game(Database(":memory:"), rng)

    outcomes = [
        game.theft_losses(("RUS",), stolen=False, aggressor=aggressor)
        for _ in range(100)
    ]
    assert outcomes.count((("RUS",), ())) == deaths
    assert outcomes.count(((), ())) == returns
    assert outcomes.count(((), ("RUS",))) == 10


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
        assert await database.inventory(CHAT, FIRST.user_id) == {"CHE": 1, **dict.fromkeys(rewards, 1)}
        with pytest.raises(GameError):
            await game.exchange(CHAT, FIRST, ("NER", "NER"))

    asyncio.run(scenario())


def test_exchange_is_free_with_an_empty_collection(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        rng = create_autospec(random.Random, instance=True)
        rng.choice.side_effect = lambda entries: entries[0]
        game = Game(database, rng)

        (first,) = await game.exchange(CHAT, FIRST, ())
        (second,) = await game.exchange(CHAT, FIRST, ())

        assert first != second
        assert {first, second} <= COUNTRIES.keys()
        assert await database.inventory(CHAT, FIRST.user_id) == {first: 1, second: 1}
        rng.random.assert_not_called()

    asyncio.run(scenario())


def test_exchange_grants_last_missing_country_regardless_of_points(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        ordered = sorted(COUNTRIES.values(), key=lambda country: country.points)
        before = dict.fromkeys((country.code for country in ordered[1:]), 1)
        weakest = ordered[0]
        strongest = ordered[-1]
        await seed(database, FIRST, before)
        game = Game(database, random.Random(1))

        assert await game.exchange(CHAT, FIRST, (strongest.code,)) == (weakest.code,)
        assert await game.exchange(CHAT, FIRST, ()) == (strongest.code,)
        with pytest.raises(GameError, match="Все страны уже собраны"):
            await game.exchange(CHAT, FIRST, (strongest.code,))
        assert await database.inventory(CHAT, FIRST.user_id) == before | {weakest.code: 1}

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


def test_theft_refills_one_at_a_time_and_cannot_overspend(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        path = str(tmp_path / "bot.db")
        database = Database(path)
        await database.initialize()
        await seed(database, FIRST, {"RUS": 1})
        await seed(database, SECOND, {"GRL": 1})
        now = 100_000
        monkeypatch.setattr("app.services.game.time", lambda: now)
        rng = create_autospec(random.Random, instance=True)
        rng.random.return_value = 0.99
        game = Game(database, rng)

        runs = await asyncio.gather(
            *(game.steal(CHAT, FIRST, SECOND.user_id, "GRL", ("RUS",)) for _ in range(6)),
            return_exceptions=True,
        )
        assert sum(isinstance(result, GameError) for result in runs) == 1
        attempts, modifiers = await game.player_status(CHAT, FIRST.user_id)
        assert attempts == Attempts(0, THEFT_REFILL)
        assert not modifiers
        assert await database.inventory(CHAT, FIRST.user_id) == {"RUS": 1}

        now += THEFT_REFILL + 9
        reopened = Database(path)
        await reopened.initialize()
        game = Game(reopened, rng)
        assert (await game.player_status(CHAT, FIRST.user_id))[0] == Attempts(1, THEFT_REFILL - 9)
        await game.steal(CHAT, FIRST, SECOND.user_id, "GRL", ("RUS",))
        assert (await game.player_status(CHAT, FIRST.user_id))[0] == Attempts(0, THEFT_REFILL - 9)
        now += 10 * THEFT_REFILL
        assert (await game.player_status(CHAT, FIRST.user_id))[0] == Attempts(5, 0)

    asyncio.run(scenario())


def test_aggressor_can_capture_on_success_and_be_removed(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {"RUS": 2, "CHE": 3})
        await seed(database, SECOND, {"GRL": 2})
        now = int(datetime(2026, 12, 7, 12, tzinfo=MOSCOW).timestamp())
        monkeypatch.setattr("app.services.game.time", lambda: now)
        rng = create_autospec(random.Random, instance=True)
        rng.random.side_effect = [0.99, 0.99] * 4 + [0.0, 0.01, 0.01]
        rng.randint.return_value = 1
        rng.sample.side_effect = lambda entries, count: entries[:count]
        game = Game(database, rng)

        for index in range(4):
            theft = await game.steal(CHAT, FIRST, SECOND.user_id, "GRL", ("RUS",))
            assert theft.became_aggressor == (index == 3)
        assert (await game.player_status(CHAT, FIRST.user_id))[1] == (Modifier.AGGRESSOR,)
        theft = await game.steal(CHAT, FIRST, SECOND.user_id, "GRL", ("RUS",))
        assert theft.stolen and theft.captured == ("RUS",)
        assert await database.inventory(CHAT, SECOND.user_id) == {"GRL": 1, "RUS": 1}

        with pytest.raises(GameError, match=str(REMOVAL_POINTS)):
            await game.remove_modifier(CHAT, FIRST, Modifier.AGGRESSOR, {"CHE": 1})
        assert (await database.inventory(CHAT, FIRST.user_id))["CHE"] == 3
        await game.remove_modifier(CHAT, FIRST, Modifier.AGGRESSOR, {"CHE": 3})
        assert (await game.player_status(CHAT, FIRST.user_id))[1] == ()
        assert await database.inventory(CHAT, FIRST.user_id) == {"RUS": 1, "GRL": 1}

    asyncio.run(scenario())


def test_aggressor_lowers_qualification_after_inactivity(tmp_path) -> None:
    from app.models import Progress

    rng = create_autospec(random.Random, instance=True)
    rng.random.return_value = 0
    game = Game(Database(str(tmp_path / "bot.db")), rng)
    progress = Progress(theft_streak=3, last_theft=100)
    assert not game.update_aggressor(progress, 100 + AGGRESSOR_DECAY, accepted=True)
    rng.random.assert_not_called()
    assert game.update_aggressor(progress, 100 + AGGRESSOR_DECAY + 10, accepted=True)


def test_group_raid_is_atomic_and_uses_shared_daily_limit(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        now = int(datetime(2026, 12, 7, 12, tzinfo=MOSCOW).timestamp())
        monkeypatch.setattr("app.services.game.time", lambda: now)
        rng = create_autospec(random.Random, instance=True)
        rng.choices.side_effect = lambda countries, *, weights, k: ["CHE"] * k
        rng.randint.side_effect = [1, 2, 8, 2, 2, 2]
        game = Game(database, rng)

        prizes = await game.start_raid(CHAT, RAID_LOCATIONS["china"], (FIRST, SECOND, THIRD))
        assert [len(copies) for _, copies in prizes] == [1, 2, 8]
        assert (await game.player_status(CHAT, THIRD.user_id))[0].remaining == 1

        new_player = Player(4, "Новый игрок")
        with pytest.raises(GameError):
            await game.start_raid(CHAT, RAID_LOCATIONS["ion"], (new_player, THIRD))
        assert (await game.player_status(CHAT, new_player.user_id))[0].remaining == 5
        assert await database.inventory(CHAT, new_player.user_id) == {}
        assert await game.remaining_raids(CHAT) == 1

        outcomes = await asyncio.gather(
            game.start_raid(CHAT, RAID_LOCATIONS["club"], (FIRST, SECOND, THIRD)),
            game.start_raid(CHAT, RAID_LOCATIONS["club"], (FIRST, SECOND, THIRD)),
            return_exceptions=True,
        )
        assert sum(isinstance(result, GameError) for result in outcomes) == 1
        assert await game.remaining_raids(CHAT) == 0
        assert (await game.player_status(CHAT, FIRST.user_id))[0].remaining == 0
        assert (await database.inventory(CHAT, THIRD.user_id))["CHE"] == 10
        assert max(rng.choices.call_args_list[0].kwargs["weights"]) > min(rng.choices.call_args_list[0].kwargs["weights"])
        assert set(rng.choices.call_args_list[-1].kwargs["weights"]) == {1}

        now = game_day(now)[1]
        assert await game.remaining_raids(CHAT) == 2

    asyncio.run(scenario())


def test_gift_moves_multiple_types_without_a_limit(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {"RUS": 30, GOLD: 1})
        await seed(database, SECOND, {"RUS": 2})
        game = Game(database)
        with pytest.raises(GameError):
            await game.give(CHAT, FIRST, SECOND, {"RUS": 31, GOLD: 1})
        assert await database.inventory(CHAT, FIRST.user_id) == {"RUS": 30, GOLD: 1}
        await game.give(CHAT, FIRST, SECOND, {"RUS": 30, GOLD: 1})
        assert await database.inventory(CHAT, FIRST.user_id) == {}
        assert await database.inventory(CHAT, SECOND.user_id) == {"RUS": 32, GOLD: 1}

    asyncio.run(scenario())


def test_casino_pays_remaining_bank_and_resets_at_moscow_midnight(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {"RUS": 4})
        await seed(database, SECOND, {"GRL": 4})
        now = int(datetime(2026, 12, 7, 23, 45, tzinfo=MOSCOW).timestamp())
        monkeypatch.setattr("app.services.game.time", lambda: now)
        rng = create_autospec(random.Random, instance=True)
        day, midnight = game_day(now)
        async with database.write(CHAT) as chat:
            await chat.save_daily(day, DailyGame(1, ["CHE"]))

        game = Game(database, rng)
        result = await game.casino(CHAT, FIRST, ("RUS", "RUS", "RUS"), 0)
        assert result.outcome == CasinoOutcome.WIN
        assert result.won == ("CHE",)
        assert await database.inventory(CHAT, FIRST.user_id) == {"RUS": 4, "CHE": 1}
        assert await game.casino_status(CHAT, FIRST.user_id) == (0, CASINO_COOLDOWN)
        with pytest.raises(GameError, match="Банк пуст"):
            await game.casino(CHAT, SECOND, ("GRL", "GRL"), 0)
        assert await game.remaining_raids(CHAT) == 1

        now = midnight
        assert await game.casino_status(CHAT, FIRST.user_id) == (30, 45 * 60)
        assert await game.remaining_raids(CHAT) == 2
        assert await game.casino_status(CHAT, SECOND.user_id) == (30, 0)

    asyncio.run(scenario())


def test_casino_streak_ludik_effects_and_expiry(tmp_path, monkeypatch) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await seed(database, FIRST, {"RUS": 20})
        now = int(datetime(2026, 12, 7, 9, tzinfo=MOSCOW).timestamp())
        monkeypatch.setattr("app.services.game.time", lambda: now)
        rng = create_autospec(random.Random, instance=True)
        rng.choices.side_effect = lambda entries, *, k: ["CHE"] * k
        rng.random.return_value = 0
        rng.randint.return_value = 5
        rng.sample.side_effect = lambda entries, size, *, counts: random.Random(17).sample(entries, size, counts=counts)
        game = Game(database, rng)

        for index in range(3):
            result = await game.casino(CHAT, FIRST, ("RUS", "RUS"), 0)
            assert result.became_ludik == (index == 2)
            now += CASINO_COOLDOWN
        assert (await game.player_status(CHAT, FIRST.user_id))[1] == (Modifier.LUDIK,)
        won = await game.casino(CHAT, FIRST, ("RUS", "RUS"), 0)
        assert len(won.won) == 2
        assert won.bank_remaining == 22
        assert len(won.ludik_bonus) == 5

        now += CASINO_COOLDOWN
        lost = await game.casino(CHAT, FIRST, ("RUS", "RUS", "RUS"), 3)
        assert lost.lost == ("RUS", "RUS", "RUS")
        assert len(lost.ludik_losses) == 5
        assert lost.bank_remaining == 22
        stock = await database.inventory(CHAT, FIRST.user_id)
        assert sum(stock.values()) == 25

        now = game_day(now)[1]
        assert (await game.player_status(CHAT, FIRST.user_id))[1] == ()

    asyncio.run(scenario())
