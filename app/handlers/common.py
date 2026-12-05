from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message


def build_common_router() -> Router:
    router = Router(name="common")

    @router.message(Command("start"))
    async def start(message: Message) -> None:
        await message.answer(
            "Я считаю грязнульки и каждый день выдаю лутерскую сводку. "
            "Закинь меня в группу и напиши /help."
        )

    @router.message(Command("help"))
    async def help_command(message: Message) -> None:
        await message.answer(
            "<b>Команды грязнульки</b>\n\n"
            "/loot [число] — забрать себе грязнульки\n"
            "/add @юзер [число] — выдать другому; можно ответом на сообщение: /add 3\n"
            "/stats — мои грязнульки\n"
            "/top — топ чата\n"
            "/daily — сводка прямо сейчас\n"
            "/settime ЧЧ:ММ — время ежедневного поста (админы)\n"
            "/autodaily on|off — автосводка (админы)"
        )

    return router
