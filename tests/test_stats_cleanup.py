import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.handlers.game import StatsCleanup


def test_stats_message_expires_after_timeout(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.STATS_SECONDS", 0.01)

    async def scenario() -> None:
        cleanup = StatsCleanup()
        message = SimpleNamespace(chat=SimpleNamespace(id=1), message_id=2, delete=AsyncMock())
        cleanup.track(message)
        await asyncio.sleep(0.03)

        message.delete.assert_awaited_once()
        assert cleanup.tasks == {}

    asyncio.run(scenario())


def test_stats_message_closes_when_theft_starts(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.STATS_SECONDS", 0.01)

    async def scenario() -> None:
        cleanup = StatsCleanup()
        message = SimpleNamespace(chat=SimpleNamespace(id=1), message_id=2, delete=AsyncMock())
        cleanup.track(message)
        await cleanup.close(message)
        await asyncio.sleep(0.03)

        message.delete.assert_awaited_once()
        assert cleanup.tasks == {}

    asyncio.run(scenario())


def test_stats_message_expires_one_minute_after_last_interaction(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.STATS_SECONDS", 0.05)

    async def scenario() -> None:
        cleanup = StatsCleanup()
        message = SimpleNamespace(chat=SimpleNamespace(id=1), message_id=2, delete=AsyncMock())
        cleanup.track(message)
        await asyncio.sleep(0.03)
        cleanup.track(message)
        await asyncio.sleep(0.03)

        message.delete.assert_not_awaited()
        await asyncio.sleep(0.04)
        message.delete.assert_awaited_once()
        assert cleanup.tasks == {}

    asyncio.run(scenario())
