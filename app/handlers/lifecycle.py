from aiogram import Router
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatMemberUpdated

from app.repositories.database import Database


def build_lifecycle_router(database: Database, default_time: str) -> Router:
    """Creates the chat configuration when the bot is added to a group."""
    router = Router(name="lifecycle")

    @router.my_chat_member()
    async def bot_membership(update: ChatMemberUpdated) -> None:
        if not update.new_chat_member.user.is_bot:
            return
        if update.new_chat_member.status in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR}:
            await database.ensure_chat_if_needed(update.chat.id, default_time)

    return router
