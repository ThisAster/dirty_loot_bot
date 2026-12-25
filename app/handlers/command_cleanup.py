import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import MessageEntityType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, TelegramObject

logger = logging.getLogger(__name__)


class CommandCleanupMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        result = await handler(event, data)
        is_command = (
            event.entities
            and event.entities[0].type == MessageEntityType.BOT_COMMAND
            and event.entities[0].offset == 0
        )
        if is_command:
            try:
                await event.delete()
            except TelegramAPIError:
                logger.debug("Could not delete command message %s in chat %s", event.message_id, event.chat.id)
        return result
