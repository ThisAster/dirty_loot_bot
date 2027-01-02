import logging
import random
from time import time

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError

from app.catalog import COUNTRIES
from app.repositories.database import Database

logger = logging.getLogger(__name__)
NEW_YEAR_EVENT = "new_year_2027"
NEW_YEAR_GIFT_SIZE = 10
NEW_YEAR_GREETING = (
    "🎄 <b>С Новым 2027 годом, грязнульщики!</b> 🎉\n\n"
    "Пусть в новом году коллекции растут, рейды приносят щедрую добычу, "
    "а удача заглядывает чаще, чем соперники в ваши карманы!\n\n"
    "🎁 Каждому зарегистрированному игроку этой беседы уже начислено "
    f"по <b>{NEW_YEAR_GIFT_SIZE} случайных грязнулек</b>. "
    "Подарки ждут в коллекции — загляните в /stats.\n\n"
    "Спасибо, что играете. Здоровья, радости и побольше приятных сюрпризов в 2027 году! 🥂"
)


async def send_new_year_gifts(bot: Bot, database: Database) -> None:
    rng = random.Random()
    await database.grant_event_gifts(
        NEW_YEAR_EVENT,
        int(time()),
        lambda: tuple(rng.choices(tuple(COUNTRIES), k=NEW_YEAR_GIFT_SIZE)),
    )
    for chat_id, recipients in await database.pending_event_chats(NEW_YEAR_EVENT):
        try:
            await bot.send_message(chat_id, NEW_YEAR_GREETING)
        except TelegramForbiddenError:
            await database.mark_event_delivered(NEW_YEAR_EVENT, chat_id)
            logger.info("Cannot publish New Year greeting to chat %s; gifts were granted", chat_id)
        except Exception:
            logger.exception("Could not send New Year greeting to chat %s", chat_id)
        else:
            await database.mark_event_delivered(NEW_YEAR_EVENT, chat_id)
            logger.info("Published New Year greeting to chat %s for %s players", chat_id, recipients)
