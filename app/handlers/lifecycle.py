import logging
from time import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatMember, ChatMemberUpdated

from app.repositories.database import Database

logger = logging.getLogger(__name__)


def _is_active(member: ChatMember) -> bool:
    status = member.status
    return status in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR} or (
        status == ChatMemberStatus.RESTRICTED and member.is_member
    )


def build_lifecycle_router(database: Database) -> Router:
    router = Router(name="lifecycle")

    @router.my_chat_member(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
    async def membership(update: ChatMemberUpdated, bot: Bot) -> None:
        active = _is_active(update.new_chat_member)
        await database.set_active(update.chat.id, active, int(time()))
        if active and not _is_active(update.old_chat_member):
            try:
                await bot.send_message(
                    update.chat.id,
                    "🌍 <b>Грязнульки</b> теперь в беседе!\n\n"
                    "Чтобы я мог очищать чат после команд, назначьте меня администратором "
                    "и включите право «Удалять сообщения». Правила игры — /help.",
                )
            except TelegramAPIError as error:
                logger.debug("Could not send join message to chat %s: %s", update.chat.id, error)

    return router
