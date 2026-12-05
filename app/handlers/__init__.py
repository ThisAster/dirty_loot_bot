from aiogram import Dispatcher

from app.config import Settings
from app.handlers.common import build_common_router
from app.handlers.daily import build_daily_router
from app.handlers.lifecycle import build_lifecycle_router
from app.handlers.loot import build_loot_router
from app.repositories.database import Database
from app.services.daily import DailyService
from app.services.loot import LootService


def setup_routers(dispatcher: Dispatcher, database: Database, settings: Settings) -> DailyService:
    """Single composition point: add a new feature router here."""
    loot = LootService(database)
    daily = DailyService(database, settings.default_daily_time, settings.timezone)
    dispatcher.include_router(build_lifecycle_router(database, settings.default_daily_time))
    dispatcher.include_router(build_common_router())
    dispatcher.include_router(build_loot_router(loot))
    dispatcher.include_router(build_daily_router(database, daily, settings.default_daily_time))
    return daily
