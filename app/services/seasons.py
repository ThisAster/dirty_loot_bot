import logging
from time import time

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError

from app.repositories.database import Database
from app.texts.game import ranking

logger = logging.getLogger(__name__)


async def send_season_results(bot: Bot, database: Database) -> None:
    now = int(time())
    await database.close_due_seasons(now)
    for season in await database.pending_seasons():
        try:
            await bot.send_message(season.chat_id, ranking(season.ranks, season=True))
        except TelegramForbiddenError:
            await database.mark_delivered(season)
            logger.info("Cannot publish results to chat %s", season.chat_id)
        except Exception:
            logger.exception("Could not send game season results to chat %s", season.chat_id)
        else:
            await database.mark_delivered(season)
