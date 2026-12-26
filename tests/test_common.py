import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.handlers.common import build_common_router


def test_start_invites_to_group_and_help_keeps_commands() -> None:
    async def scenario() -> None:
        router = build_common_router()
        handlers = {item.callback.__name__: item.callback for item in router.message.handlers}

        start_message = SimpleNamespace(answer=AsyncMock())
        await handlers["start_command"](start_message)
        start_text = start_message.answer.await_args.args[0]
        assert "Добавь меня в беседу" in start_text
        assert "Удалять сообщения" in start_text
        assert "/loot" not in start_text

        help_message = SimpleNamespace(answer=AsyncMock())
        await handlers["help_command"](help_message)
        assert "/loot" in help_message.answer.await_args.args[0]

    asyncio.run(scenario())
