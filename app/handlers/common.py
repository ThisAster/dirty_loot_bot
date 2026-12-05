from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.catalog import COUNTRIES


def build_common_router() -> Router:
    router = Router(name="common")

    @router.message(Command("start", "help"))
    async def help_command(message: Message) -> None:
        await message.answer(
            f"🌍 <b>Грязнульки</b>\n\n"
            f"Собери одновременно все {len(COUNTRIES)} стран в своей коллекции.\n\n"
            "/loot — случайная страна раз в 20 минут. Повторы складываются.\n"
            "/stats — коллекция. Ответь этой командой на сообщение другого игрока, "
            "чтобы посмотреть его страны и выбрать цель кражи.\n"
            "/exchange — обмен до 10 копий на одну или две недостающие страны.\n"
            "/duel — открытый вызов. Для личного вызова ответь игроку этой командой. "
            "Нужны ставка и ещё одна копия на бой. Проигравший теряет бойца и отдаёт ставку.\n"
            "/top — рейтинг по числу стран на руках. Каждые трое суток первые двое получают "
            "по золотой грязнульке. В отряде она повышает шанс кражи до 90%.\n\n"
            "Игровые команды доступны в группе."
        )

    return router
