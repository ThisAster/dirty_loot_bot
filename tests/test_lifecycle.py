import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.enums import ChatMemberStatus

from app.handlers.lifecycle import build_lifecycle_router


def test_join_message_is_sent_only_when_bot_enters_group() -> None:
    async def scenario() -> None:
        database = SimpleNamespace(set_active=AsyncMock())
        bot = SimpleNamespace(send_message=AsyncMock())
        router = build_lifecycle_router(database)
        membership = router.my_chat_member.handlers[0].callback

        def update(old_status, new_status):
            return SimpleNamespace(
                chat=SimpleNamespace(id=-100),
                old_chat_member=SimpleNamespace(status=old_status),
                new_chat_member=SimpleNamespace(status=new_status),
            )

        await membership(update(ChatMemberStatus.LEFT, ChatMemberStatus.MEMBER), bot)
        text = bot.send_message.await_args.args[1]
        assert "Удалять сообщения" in text
        assert "/help" in text
        assert database.set_active.await_args.args[:2] == (-100, True)

        bot.send_message.reset_mock()
        await membership(update(ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR), bot)
        bot.send_message.assert_not_awaited()

        await membership(update(ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.LEFT), bot)
        bot.send_message.assert_not_awaited()

    asyncio.run(scenario())
