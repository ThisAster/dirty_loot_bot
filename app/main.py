import asyncio
import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.config import Settings
from app.handlers import setup_routers
from app.repositories.database import Database


async def run() -> None:
    settings = Settings()
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    database = Database(str(settings.database_path))
    await database.initialize()

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dispatcher = Dispatcher()
    daily = setup_routers(dispatcher, database, settings)

    zone = ZoneInfo(settings.timezone)
    scheduler = AsyncIOScheduler(timezone=zone)

    async def scheduled_reports() -> None:
        now = datetime.now(zone)
        await daily.send_due_reports(bot, now.strftime("%H:%M"))

    scheduler.add_job(scheduled_reports, "cron", second=0, id="daily_reports", replace_existing=True)
    scheduler.start()
    try:
        await dispatcher.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    asyncio.run(run())


if __name__ == "__main__":
    main()
