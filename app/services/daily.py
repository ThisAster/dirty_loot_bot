import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError

from app.repositories.database import Database
from app.texts.daily import daily_report

logger = logging.getLogger(__name__)


class DailyService:
    def __init__(self, database: Database, default_time: str, timezone: str) -> None:
        self.database = database
        self.default_time = default_time
        self.zone = ZoneInfo(timezone)

    async def build_report(self, chat_id: int) -> str:
        now = datetime.now(self.zone)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        total = await self.database.get_loot_since(chat_id, today_start)
        leaders = await self.database.get_top_since(chat_id, today_start, limit=1)
        return daily_report(total, leaders[0] if leaders else None)

    async def send_due_reports(self, bot: Bot, current_time: str) -> None:
        for chat_id in await self.database.list_daily_chats(current_time):
            try:
                await bot.send_message(chat_id, await self.build_report(chat_id))
            except TelegramForbiddenError:
                logger.info("Bot was removed or blocked in chat %s", chat_id)
            except Exception:
                logger.exception("Could not send daily report to chat %s", chat_id)
