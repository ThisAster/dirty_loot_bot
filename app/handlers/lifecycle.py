from time import time

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.types import ChatMemberUpdated

from app.repositories.database import Database


def build_lifecycle_router(database: Database) -> Router:
    router = Router(name="lifecycle")

    @router.my_chat_member(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
    async def membership(update: ChatMemberUpdated) -> None:
        status = update.new_chat_member.status
        if status in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.RESTRICTED}:
            active = status != ChatMemberStatus.RESTRICTED or update.new_chat_member.is_member
        else:
            active = False
        await database.set_active(update.chat.id, active, int(time()))

    return router
