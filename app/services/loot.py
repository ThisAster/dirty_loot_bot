from html import escape

from aiogram.types import User

from app.repositories.database import Database
from app.texts.daily import loot_reply, plural


class LootService:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def award(self, chat_id: int, user: User, amount: int) -> str:
        total = await self.database.add_loot(
            chat_id=chat_id,
            user_id=user.id,
            display_name=user.full_name,
            username=user.username,
            amount=amount,
        )
        return loot_reply(escape(user.full_name), amount, total)

    async def personal_stats(self, chat_id: int, user: User) -> str:
        player = await self.database.get_player(chat_id, user.id)
        amount = player.loot if player else 0
        return f"<b>{escape(user.full_name)}</b>, у тебя <b>{amount}</b> {plural(amount)}. Не сбавляй темп."

    async def leaderboard(self, chat_id: int) -> str:
        top = await self.database.get_top(chat_id)
        if not top:
            return "Топ пока пустой. Пора кому-то залутать первую грязнульку: /loot"
        medals = ("🥇", "🥈", "🥉")
        rows = ["<b>Топ грязнульки</b>"]
        for index, player in enumerate(top, start=1):
            mark = medals[index - 1] if index <= len(medals) else f"{index}."
            rows.append(f"{mark} {escape(player.display_name)} — <b>{player.loot}</b> {plural(player.loot)}")
        return "\n".join(rows)
