from aiogram import Dispatcher

from app.handlers.command_cleanup import CommandCleanupMiddleware
from app.handlers.common import build_common_router
from app.handlers.game import build_game_router
from app.handlers.lifecycle import build_lifecycle_router
from app.handlers.raid import build_raid_router
from app.repositories.database import Database
from app.services.game import Game


def setup_routers(dispatcher: Dispatcher, database: Database) -> None:
    game = Game(database)
    dispatcher.message.middleware(CommandCleanupMiddleware(database))
    dispatcher.include_router(build_lifecycle_router(database))
    dispatcher.include_router(build_common_router())
    dispatcher.include_router(build_game_router(game))
    dispatcher.include_router(build_raid_router(game))
