import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import DeleteMessage, SendMessage
from aiogram.types import Chat, Message, User

from app.mechanics import MOSCOW
from app.repositories.database import Database
from app.services.message_cleanup import BotMessageTracker, cleanup_bot_messages


def test_tracker_remembers_group_messages_and_forgets_deleted_messages(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        tracker = BotMessageTracker(database)
        bot = SimpleNamespace(id=123)
        date = datetime(2026, 12, 25, 12, tzinfo=MOSCOW)

        async def send(_, method):
            return Message(
                message_id=10,
                date=date,
                chat=Chat(id=method.chat_id, type="supergroup" if method.chat_id < 0 else "private"),
                from_user=User(id=123, is_bot=True, first_name="Bot"),
            )

        await tracker(send, bot, SendMessage(chat_id=-10, text="test"))
        await tracker(send, bot, SendMessage(chat_id=10, text="test"))
        reopened = Database(str(tmp_path / "bot.db"))
        assert await reopened.bot_messages_before(int(datetime(2026, 12, 26, tzinfo=MOSCOW).timestamp())) == [(-10, 10)]

        async def delete(_, method):
            return True

        await tracker(delete, bot, DeleteMessage(chat_id=-10, message_id=10))
        assert await reopened.bot_messages_before(int(datetime(2026, 12, 26, tzinfo=MOSCOW).timestamp())) == []

    asyncio.run(scenario())


def test_midnight_cleanup_deletes_previous_day_and_keeps_failed_or_new_messages(tmp_path) -> None:
    async def scenario() -> None:
        database = Database(str(tmp_path / "bot.db"))
        await database.initialize()
        yesterday = datetime(2026, 12, 25, 12, tzinfo=MOSCOW)
        today = datetime(2026, 12, 26, 0, 0, 1, tzinfo=MOSCOW)
        old = datetime(2026, 12, 23, 12, tzinfo=MOSCOW)
        for message_id, sent_at in [(1, yesterday), (2, yesterday), (3, today), (4, old)]:
            await database.record_bot_message(-10, message_id, int(sent_at.timestamp()))

        async def delete(chat_id, message_id):
            if message_id == 2:
                raise TelegramBadRequest(
                    method=DeleteMessage(chat_id=chat_id, message_id=message_id),
                    message="can't be deleted",
                )

        bot = SimpleNamespace(delete_message=AsyncMock(side_effect=delete))
        await cleanup_bot_messages(bot, database, datetime(2026, 12, 26, 0, 1, tzinfo=MOSCOW))

        assert bot.delete_message.await_args_list == [call(-10, 1), call(-10, 2)]
        assert await database.bot_messages_before(int(datetime(2026, 12, 27, tzinfo=MOSCOW).timestamp())) == [
            (-10, 2), (-10, 3)
        ]

    asyncio.run(scenario())
