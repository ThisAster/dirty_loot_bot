import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType, MessageEntityType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, TelegramObject

from app.repositories.database import Database

logger = logging.getLogger(__name__)


class CommandCleanupMiddleware(BaseMiddleware):
    def __init__(self, database: Database) -> None:
        self.database = database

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
            command = (event.text or "")[: event.entities[0].length].split("@", 1)[0]
            if command == "/loot" and event.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}:
                try:
                    await self.database.record_loot_command(
                        event.chat.id, event.message_id, int(event.date.timestamp())
                    )
                except Exception:
                    logger.exception("Could not track loot command %s in chat %s", event.message_id, event.chat.id)
                return result
            try:
                await event.delete()
            except TelegramAPIError:
                logger.debug("Could not delete command message %s in chat %s", event.message_id, event.chat.id)
        return result
