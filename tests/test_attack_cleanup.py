import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import DeleteMessage
from aiogram.types import User

from app.handlers.game import Draft, GameRouter
from app.models import Player


class AttackMessage:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(id=-100)
        self.message_id = 42
        self.delete = AsyncMock()
        self.edit_text = AsyncMock()


def workflow() -> GameRouter:
    database = SimpleNamespace(inventory=AsyncMock(return_value={"RUS": 1}))
    return GameRouter(SimpleNamespace(database=database))


def test_attack_message_expires_after_one_minute_of_inactivity(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.ATTACK_SECONDS", 0.02)

    async def scenario() -> None:
        game = workflow()
        sent = AttackMessage()
        source = SimpleNamespace(answer=AsyncMock(return_value=sent))
        draft = Draft(sent.chat.id, Player(1, "Атакующий"), "theft_target", Player(2, "Цель"))

        await game.open(source, draft)
        await asyncio.sleep(0.04)

        sent.delete.assert_awaited_once()
        assert draft.key not in game.drafts
        assert game.attack_tasks == {}

    asyncio.run(scenario())


def test_attack_timeout_resets_after_button_press(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.ATTACK_SECONDS", 0.2)
    monkeypatch.setattr("app.handlers.game.Message", AttackMessage)

    async def scenario() -> None:
        game = workflow()
        sent = AttackMessage()
        source = SimpleNamespace(answer=AsyncMock(return_value=sent))
        draft = Draft(sent.chat.id, Player(1, "Атакующий"), "theft_target", Player(2, "Цель"))
        await game.open(source, draft)

        await asyncio.sleep(0.06)
        query = SimpleNamespace(
            message=sent,
            data=draft.callback("pick-RUS"),
            from_user=User(id=1, is_bot=False, first_name="Атакующий"),
            answer=AsyncMock(),
        )
        await game.handle(query)
        assert draft.phase == "theft_crew"
        await asyncio.sleep(0.15)
        sent.delete.assert_not_awaited()

        await asyncio.sleep(0.08)
        sent.delete.assert_awaited_once()
        assert draft.key not in game.drafts

    asyncio.run(scenario())


def test_attack_expiration_survives_telegram_delete_error(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.ATTACK_SECONDS", 0.02)

    async def scenario() -> None:
        game = workflow()
        sent = AttackMessage()
        sent.delete.side_effect = TelegramBadRequest(
            method=DeleteMessage(chat_id=sent.chat.id, message_id=sent.message_id),
            message="message can't be deleted",
        )
        source = SimpleNamespace(answer=AsyncMock(return_value=sent))
        draft = Draft(sent.chat.id, Player(1, "Атакующий"), "theft_target", Player(2, "Цель"))

        await game.open(source, draft)
        await asyncio.sleep(0.04)

        sent.delete.assert_awaited_once()
        assert draft.key not in game.drafts
        assert game.attack_tasks == {}

    asyncio.run(scenario())


def test_completed_attack_stops_inactivity_cleanup(monkeypatch) -> None:
    monkeypatch.setattr("app.handlers.game.ATTACK_SECONDS", 0.02)
    monkeypatch.setattr("app.handlers.game.Message", AttackMessage)

    async def scenario() -> None:
        game = workflow()
        sent = AttackMessage()
        source = SimpleNamespace(answer=AsyncMock(return_value=sent))
        draft = Draft(sent.chat.id, Player(1, "Атакующий"), "theft_target", Player(2, "Цель"))
        await game.open(source, draft)

        query = SimpleNamespace(
            message=sent,
            data=draft.callback("cancel"),
            from_user=User(id=1, is_bot=False, first_name="Атакующий"),
            answer=AsyncMock(),
        )
        await game.handle(query)
        await asyncio.sleep(0.04)

        assert draft.key not in game.drafts
        assert game.attack_tasks == {}
        sent.delete.assert_not_awaited()
        sent.edit_text.assert_awaited_once()

    asyncio.run(scenario())
