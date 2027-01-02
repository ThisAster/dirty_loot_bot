import asyncio
import logging
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import Settings
from app.handlers import setup_routers
from app.mechanics import MOSCOW
from app.repositories.database import Database
from app.services.message_cleanup import BotMessageTracker, cleanup_daily_messages
from app.services.new_year import send_new_year_gifts
from app.services.seasons import send_season_results


async def run() -> None:
    settings = Settings()
    Path(settings.database_path).parent.mkdir(parents=True, exist_ok=True)
    database = Database(str(settings.database_path))
    await database.initialize()

    async with Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML)) as bot:
        bot.session.middleware(BotMessageTracker(database))
        await cleanup_daily_messages(bot, database)
        await send_new_year_gifts(bot, database)
        dispatcher = Dispatcher()
        setup_routers(dispatcher, database)
        scheduler = AsyncIOScheduler()
        scheduler.add_job(send_season_results, "cron", second=0, args=(bot, database), id="game_seasons")
        scheduler.add_job(send_new_year_gifts, "cron", second=15, args=(bot, database), id="new_year_2027")
        scheduler.add_job(
            cleanup_daily_messages,
            "cron",
            hour=0,
            minute=0,
            second=0,
            timezone=MOSCOW,
            args=(bot, database),
            id="daily_messages_cleanup",
        )
        scheduler.start()
        try:
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            scheduler.shutdown(wait=False)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    asyncio.run(run())


if __name__ == "__main__":
    main()
