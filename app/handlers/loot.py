from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from app.services.loot import LootService

MAX_LOOT_PER_COMMAND = 1_000


def _positive_number(raw: str | None, default: int = 1) -> int | None:
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip().split()[0])
    except ValueError:
        return None
    return value if 0 < value <= MAX_LOOT_PER_COMMAND else None


def build_loot_router(service: LootService) -> Router:
    router = Router(name="loot")

    @router.message(Command("loot"))
    async def loot(message: Message, command: CommandObject) -> None:
        if message.from_user is None:
            return
        amount = _positive_number(command.args)
        if amount is None:
            await message.reply("Напиши число от 1 до 1000, например: /loot 3")
            return
        await message.reply(await service.award(message.chat.id, message.from_user, amount))

    @router.message(Command("add"))
    async def add(message: Message, command: CommandObject) -> None:
        if message.reply_to_message and message.reply_to_message.from_user:
            target = message.reply_to_message.from_user
            amount = _positive_number(command.args)
        else:
            await message.reply("Ответь на сообщение человека командой <code>/add 3</code>.")
            return
        if amount is None:
            await message.reply("Напиши число от 1 до 1000, например: /add 3")
            return
        await message.reply(await service.award(message.chat.id, target, amount))

    @router.message(Command("stats"))
    async def stats(message: Message) -> None:
        if message.from_user:
            await message.reply(await service.personal_stats(message.chat.id, message.from_user))

    @router.message(Command("top"))
    async def top(message: Message) -> None:
        await message.reply(await service.leaderboard(message.chat.id))

    return router
