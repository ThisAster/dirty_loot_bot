import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.enums import ChatMemberStatus
from aiogram.filters import CommandObject
from aiogram.types import User

from app.catalog import COUNTRIES
from app.handlers.game import build_game_router, player_by_username, profile
from app.models import Attempts, Player
from app.repositories.database import Database
from app.services.game import Game

CHAT_ID = -100123
ACTOR = User(id=1, is_bot=False, first_name="Атакующий", username="attacker")
TARGET = User(id=2, is_bot=False, first_name="Цель", username="target_user")


def message(user: User, reply_to: User | None = None):
    chat = SimpleNamespace(id=CHAT_ID)
    return SimpleNamespace(
        chat=chat,
        from_user=user,
        reply_to_message=SimpleNamespace(from_user=reply_to) if reply_to else None,
        answer=AsyncMock(return_value=SimpleNamespace(chat=chat, message_id=100)),
    )


def handler(router, name: str):
    return next(item.callback for item in router.message.handlers if item.callback.__name__ == name)


def test_loot_replies_to_command_for_drop_and_cooldown() -> None:
    async def scenario() -> None:
        game = SimpleNamespace(draw=AsyncMock(side_effect=[("RUS", 1), (None, 600)]))
        loot = handler(build_game_router(game), "loot")
        command = message(ACTOR)
        command.reply = AsyncMock()

        await loot(command)
        assert "Выпала" in command.reply.await_args.args[0]
        await loot(command)
        assert "Следующая попытка" in command.reply.await_args.args[0]
        assert command.reply.await_count == 2
        command.answer.assert_not_awaited()

    asyncio.run(scenario())


def test_stats_buttons_only_change_pages() -> None:
    stock = {code: 1 for code in list(COUNTRIES)[:9]}
    _, markup = profile(Player(ACTOR.id, ACTOR.full_name), stock, 0, Attempts(5, 0), ())
    assert markup is not None
    assert [button.text for row in markup.inline_keyboard for button in row] == ["Дальше ›"]


def test_stats_is_separate_from_attack_and_supports_all_target_forms(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        async with database.write(CHAT_ID) as chat:
            await chat.register(Player(TARGET.id, TARGET.full_name, TARGET.username))
            await chat.change(TARGET.id, "RUS", 1)
            await chat.register(Player(ACTOR.id, ACTOR.full_name, ACTOR.username))
            await chat.change(ACTOR.id, "CHE", 1)
        router = build_game_router(Game(database))
        stats = handler(router, "stats")
        attack = handler(router, "attack")
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(
            user=TARGET, status=ChatMemberStatus.MEMBER,
        )))

        own = message(ACTOR)
        await stats(own, CommandObject(command="stats"), bot)
        assert "Атакующий" in own.answer.await_args.args[0]
        assert own.answer.await_args.kwargs["reply_markup"] is None

        replied = message(ACTOR, TARGET)
        await stats(replied, CommandObject(command="stats"), bot)
        assert "Цель" in replied.answer.await_args.args[0]

        by_name = message(ACTOR)
        await stats(by_name, CommandObject(command="stats", args="@TARGET_USER"), bot)
        assert "Цель" in by_name.answer.await_args.args[0]

        no_target = message(ACTOR)
        await attack(no_target, CommandObject(command="attack"), bot)
        assert "/attack @username" in no_target.answer.await_args.args[0]

        replied_attack = message(ACTOR, TARGET)
        await attack(replied_attack, CommandObject(command="attack"), bot)
        assert "выбери цель у Цель" in replied_attack.answer.await_args.args[0]

        named_attack = message(ACTOR)
        await attack(named_attack, CommandObject(command="attack", args="@target_user"), bot)
        assert "выбери цель у Цель" in named_attack.answer.await_args.args[0]

    asyncio.run(scenario())


def test_changed_username_cannot_select_old_player(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        await database.register_player(CHAT_ID, Player(TARGET.id, TARGET.full_name, "old_name"))
        changed = User(id=TARGET.id, is_bot=False, first_name="Цель", username="new_name")
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(
            user=changed, status=ChatMemberStatus.MEMBER,
        )))

        assert await player_by_username(bot, Game(database), CHAT_ID, "old_name") is None
        assert await database.username_candidates(CHAT_ID, "old_name") == []
        assert await database.username_candidates(CHAT_ID, "new_name") == [
            Player(TARGET.id, TARGET.full_name, "new_name")
        ]

    asyncio.run(scenario())
