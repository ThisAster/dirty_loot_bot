import re

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from app.repositories.database import Database
from app.services.daily import DailyService

TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


async def _is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    member = await bot.get_chat_member(chat_id, user_id)
    return member.status in {"creator", "administrator"}


def build_daily_router(database: Database, daily: DailyService, default_time: str) -> Router:
    router = Router(name="daily")

    @router.message(Command("daily"))
    async def daily_now(message: Message) -> None:
        await database.ensure_chat_if_needed(message.chat.id, default_time)
        await message.reply(await daily.build_report(message.chat.id))

    @router.message(Command("settime"))
    async def settime(message: Message, command: CommandObject, bot: Bot) -> None:
        if message.from_user is None or not await _is_admin(bot, message.chat.id, message.from_user.id):
            await message.reply("Настраивать расписание могут только админы чата.")
            return
        time = (command.args or "").strip()
        if not TIME_RE.fullmatch(time):
            await message.reply("Формат такой: <code>/settime 20:00</code>")
            return
        await database.set_daily_time(message.chat.id, time, default_time)
        await message.reply(f"Готово. Ежедневная сводка будет приходить в <b>{time}</b>.")

    @router.message(Command("autodaily"))
    async def autodaily(message: Message, command: CommandObject, bot: Bot) -> None:
        if message.from_user is None or not await _is_admin(bot, message.chat.id, message.from_user.id):
            await message.reply("Включать расписание могут только админы чата.")
            return
        option = (command.args or "").strip().lower()
        if option not in {"on", "off", "вкл", "выкл"}:
            await message.reply("Используй <code>/autodaily on</code> или <code>/autodaily off</code>.")
            return
        enabled = option in {"on", "вкл"}
        await database.set_daily_enabled(message.chat.id, enabled, default_time)
        await message.reply("Автосводка включена." if enabled else "Автосводка выключена.")

    return router
