import asyncio
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable

from aiogram import Bot
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.methods import DeleteMessage
from aiogram.methods.base import TelegramMethod
from aiogram.types import Message

from app.mechanics import MOSCOW
from app.repositories.database import Database

logger = logging.getLogger(__name__)
MAX_DELETE_AGE = 48 * 60 * 60


class BotMessageTracker:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def __call__(
        self,
        make_request: Callable[[Bot, TelegramMethod[Any]], Awaitable[Any]],
        bot: Bot,
        method: TelegramMethod[Any],
    ) -> Any:
        result = await make_request(bot, method)
        try:
            if isinstance(method, DeleteMessage) and result and isinstance(method.chat_id, int):
                await self.database.forget_bot_message(method.chat_id, method.message_id)
            else:
                messages = result if isinstance(result, list) else [result]
                for message in messages:
                    if (
                        isinstance(message, Message)
                        and message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}
                        and message.from_user is not None
                        and message.from_user.id == bot.id
                    ):
                        await self.database.record_bot_message(
                            message.chat.id, message.message_id, int(message.date.timestamp())
                        )
        except Exception:
            logger.exception("Could not update the bot message cleanup list")
        return result


async def cleanup_daily_messages(bot: Bot, database: Database, now: datetime | None = None) -> None:
    now = now or datetime.now(MOSCOW)
    midnight = now.astimezone(MOSCOW).replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = int(midnight.timestamp())
    expired_cutoff = int(now.timestamp()) - MAX_DELETE_AGE
    await database.forget_expired_bot_messages(expired_cutoff)
    await database.forget_expired_loot_commands(expired_cutoff)
    for messages, forget in (
        (await database.bot_messages_before(cutoff), database.forget_bot_message),
        (await database.loot_commands_before(cutoff), database.forget_loot_command),
    ):
        for chat_id, message_id in messages:
            for attempt in range(3):
                try:
                    await bot.delete_message(chat_id, message_id)
                except TelegramRetryAfter as error:
                    if attempt == 2:
                        logger.warning("Could not delete message %s in chat %s after retries", message_id, chat_id)
                    else:
                        await asyncio.sleep(error.retry_after)
                except TelegramAPIError:
                    logger.warning("Could not delete message %s in chat %s", message_id, chat_id)
                    break
                else:
                    await forget(chat_id, message_id)
                    break
