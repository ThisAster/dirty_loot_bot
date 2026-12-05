import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from secrets import token_urlsafe
from time import monotonic

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from app.catalog import COUNTRIES, GOLD, TRINKETS
from app.models import Player
from app.services.game import EXCHANGE_LIMIT, RAID_LIMIT, Game, GameError, raid_chance
from app.texts.game import item, ranking

PAGE_SIZE = 8
DRAFT_SECONDS = 10 * 60


def player(user: User) -> Player:
    return Player(user.id, user.full_name)


def reply_target(message: Message) -> Player | None:
    if message.reply_to_message and message.reply_to_message.from_user:
        user = message.reply_to_message.from_user
        if not user.is_bot:
            return player(user)
    return None


def button(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=label, callback_data=data)


def keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup | None:
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def inventory_page(stock: dict[str, int], page: int) -> tuple[list[tuple[str, int]], int, int]:
    entries = sorted(stock.items(), key=lambda entry: (entry[0] != GOLD, TRINKETS[entry[0]].name))
    last_page = max(0, (len(entries) - 1) // PAGE_SIZE)
    page = min(max(0, page), last_page)
    start = page * PAGE_SIZE
    return entries[start : start + PAGE_SIZE], page, last_page


def pagination(page: int, last_page: int, callback: Callable[[int], str]) -> list[InlineKeyboardButton]:
    row = []
    if page > 0:
        row.append(button("‹ Назад", callback(page - 1)))
    if page < last_page:
        row.append(button("Дальше ›", callback(page + 1)))
    return row


def profile(owner: Player, stock: dict[str, int], page: int) -> tuple[str, InlineKeyboardMarkup | None]:
    entries, page, last_page = inventory_page(stock, page)
    country_count = len(stock.keys() & COUNTRIES.keys())
    lines = [
        f"<b>{escape(owner.display_name)}</b>",
        f"Страны: {country_count}/{len(COUNTRIES)} · копии: {sum(stock.values())}",
    ]
    if country_count == len(COUNTRIES):
        lines.append("🌍 Коллекция собрана!")
    if not entries:
        lines.append("Коллекция пока пуста. Первый дроп — /loot.")
        return "\n".join(lines), None
    lines.append("")
    lines.extend(item(code, quantity) for code, quantity in entries)
    if last_page:
        lines.append(f"Страница {page + 1}/{last_page + 1}")
    nav = pagination(page, last_page, lambda number: f"stats:{owner.user_id}:{number}")
    rows = [nav] if nav else []
    rows.append([button("Выбрать цель кражи", f"raid:{owner.user_id}")])
    return "\n".join(lines), keyboard(rows)


@dataclass
class Draft:
    chat_id: int
    owner: Player
    phase: str
    other: Player | None = None
    key: str = field(default_factory=lambda: token_urlsafe(7))
    revision: int = 0
    page: int = 0
    target: str | None = None
    selected: list[str] = field(default_factory=list)
    first_stake: str | None = None
    second_stake: str | None = None
    message_id: int | None = None
    buttons: set[str] = field(default_factory=set)
    expires_at: float = field(default_factory=lambda: monotonic() + DRAFT_SECONDS)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def callback(self, action: str) -> str:
        return f"play:{self.key}:{self.revision}:{action}"

    def move(self, phase: str) -> None:
        self.phase = phase
        self.page = 0

    def remember_buttons(self, markup: InlineKeyboardMarkup | None) -> None:
        rows = markup.inline_keyboard if markup else []
        self.buttons = {entry.callback_data for row in rows for entry in row if entry.callback_data}


class GameRouter:
    def __init__(self, game: Game) -> None:
        self.game = game
        self.drafts: dict[str, Draft] = {}

    async def open(self, message: Message, draft: Draft) -> None:
        now = monotonic()
        expired_keys = [key for key, active in self.drafts.items() if active.expires_at <= now]
        for key in expired_keys:
            self.drafts.pop(key, None)
        text, markup = await self.render(draft)
        draft.remember_buttons(markup)
        self.drafts[draft.key] = draft
        try:
            sent = await message.reply(text, reply_markup=markup)
            draft.message_id = sent.message_id
        except Exception:
            self.drafts.pop(draft.key, None)
            raise

    async def select(self, draft: Draft, title: str, user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
        stock = await self.game.database.inventory(draft.chat_id, user_id)
        picked = Counter(draft.selected)
        stock = {code: count - picked[code] for code, count in stock.items() if count > picked[code]}
        entries, page, last_page = inventory_page(stock, draft.page)
        rows = [[button(item(code, count), draft.callback(f"pick-{code}"))] for code, count in entries]
        nav = pagination(page, last_page, lambda number: draft.callback(f"page-{number}"))
        if nav:
            rows.append(nav)
        if draft.selected:
            rows.append([
                button("Убрать последнюю", draft.callback("undo")),
                button("Подтвердить", draft.callback("finish")),
            ])
        rows.append([button("Отмена", draft.callback("cancel"))])
        if last_page:
            title += f"\nСтраница {page + 1}/{last_page + 1}"
        if not entries:
            title += "\nСвободных копий больше нет."
        return title, keyboard(rows)

    async def render(self, draft: Draft) -> tuple[str, InlineKeyboardMarkup | None]:
        owner = escape(draft.owner.display_name)
        other = escape(draft.other.display_name) if draft.other else ""
        if draft.phase == "raid_target":
            return await self.select(draft, f"🕵️ {owner}, выбери цель у {other}.", draft.other.user_id)
        if draft.phase in {"raid_crew", "exchange"}:
            limit = RAID_LIMIT if draft.phase == "raid_crew" else EXCHANGE_LIMIT
            if draft.phase == "raid_crew":
                title = f"🕵️ Цель — {item(draft.target)}.\n{owner}, выбери отряд до {limit} копий."
                if draft.selected:
                    chance = raid_chance(draft.target, tuple(draft.selected))
                    title += f"\nШанс кражи: {chance:.0%}"
            else:
                title = f"🔄 {owner}, выбери до {limit} копий для обмена."
            if draft.selected:
                selection = ", ".join(item(code, quantity) for code, quantity in Counter(draft.selected).items())
                title += f"\nВыбрано {len(draft.selected)}/{limit}:\n{selection}"
            return await self.select(draft, title, draft.owner.user_id)
        if draft.phase == "duel_first":
            return await self.select(draft, f"⚔️ {owner}, выбери свою ставку.", draft.owner.user_id)
        if draft.phase == "duel_invite":
            target = f" вызывает {other}" if draft.other else " бросает вызов чату"
            return (
                f"⚔️ {owner}{target}.\nСтавка: {item(draft.first_stake)}.",
                keyboard([[
                    button("Выбрать ставку", draft.callback("join")),
                    button("Отмена", draft.callback("cancel")),
                ]]),
            )
        if draft.phase == "duel_second":
            return await self.select(
                draft, f"⚔️ {other}, выбери свою ставку. Ставка {owner}: {item(draft.first_stake)}.",
                draft.other.user_id,
            )
        return (
            f"⚔️ {owner} и {other}\n"
            f"Ставка {owner}: {item(draft.first_stake)}\n"
            f"Ставка {other}: {item(draft.second_stake)}\n\n"
            f"{owner}, подтверди бой. Для каждой стороны бот случайно выберет бойца из остальных копий.",
            keyboard([[
                button("Начать бой", draft.callback("finish")),
                button("Отмена", draft.callback("cancel")),
            ]]),
        )

    def authorize(self, draft: Draft, actor: Player, action: str) -> None:
        is_owner = actor.user_id == draft.owner.user_id
        is_other = draft.other is not None and actor.user_id == draft.other.user_id
        if action == "cancel":
            if is_owner or (is_other and draft.phase.startswith("duel_")):
                return
        elif draft.phase == "duel_invite" and action == "join":
            if not is_owner and (draft.other is None or is_other):
                return
        elif draft.phase == "duel_second":
            if is_other:
                return
        elif draft.phase != "duel_invite" and is_owner:
            return
        raise GameError("Эта кнопка предназначена для другого игрока.")

    async def choose(self, draft: Draft, actor: Player, code: str) -> None:
        user_id = draft.other.user_id if draft.phase == "raid_target" else actor.user_id
        stock = await self.game.database.inventory(draft.chat_id, user_id)
        if stock.get(code, 0) <= draft.selected.count(code):
            raise GameError("Этой копии уже нет в коллекции.")
        if draft.phase == "raid_target":
            draft.target = code
            draft.move("raid_crew")
        elif draft.phase in {"raid_crew", "exchange"}:
            limit = RAID_LIMIT if draft.phase == "raid_crew" else EXCHANGE_LIMIT
            if len(draft.selected) == limit:
                raise GameError(f"Уже выбрано максимальное число копий ({limit}).")
            draft.selected.append(code)
        elif draft.phase in {"duel_first", "duel_second"}:
            if sum(stock.values()) < 2:
                raise GameError("Для дуэли нужны грязнулька на ставку и ещё одна на бой.")
            if draft.phase == "duel_first":
                draft.first_stake = code
                draft.move("duel_invite")
            else:
                draft.second_stake = code
                draft.move("duel_confirm")
        else:
            raise GameError("На этом шаге нельзя выбрать грязнульку.")

    async def finish(self, draft: Draft) -> str:
        if draft.phase == "raid_crew":
            result = await self.game.raid(
                draft.chat_id, draft.owner, draft.other.user_id, draft.target, tuple(draft.selected)
            )
            header = f"🕵️ {escape(draft.owner.display_name)} → {escape(draft.other.display_name)}\n"
            if result.stolen:
                text = f"Кража удалась. Добыча: {item(draft.target)}."
            else:
                text = f"Кража провалилась. {item(draft.target)} осталась у владельца."
            if result.losses:
                losses = ", ".join(item(code, quantity) for code, quantity in Counter(result.losses).items())
                text += f"\nПогибли: {losses}."
            return f"{header}{text}\nШанс кражи был {result.chance:.0%}."
        if draft.phase == "exchange":
            rewards = await self.game.exchange(draft.chat_id, draft.owner, tuple(draft.selected))
            return f"🔄 Обмен игрока {escape(draft.owner.display_name)}:\n" + "\n".join(map(item, rewards))
        if draft.phase == "duel_confirm":
            result = await self.game.duel(
                draft.chat_id, draft.owner, draft.other, (draft.first_stake, draft.second_stake)
            )
            won = result.winner_id == draft.owner.user_id
            winner = draft.owner if won else draft.other
            loser = draft.other if won else draft.owner
            fallen = result.opponent_fighter if won else result.challenger_fighter
            return (
                f"⚔️ {escape(draft.owner.display_name)}: {item(result.challenger_fighter)}\n"
                f"{escape(draft.other.display_name)}: {item(result.opponent_fighter)}\n\n"
                f"Победитель — {escape(winner.display_name)}. "
                f"Ставка от {escape(loser.display_name)}: {item(result.transferred_stake)}.\n"
                f"Погибла {item(fallen)}. Шанс победы инициатора был {result.challenger_chance:.0%}."
            )
        raise GameError("Пока рано подтверждать действие.")

    async def handle(self, query: CallbackQuery) -> None:
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, key, revision, action = query.data.split(":", 3)
        draft = self.drafts.get(key)
        if draft is None or draft.chat_id != query.message.chat.id or draft.message_id != query.message.message_id:
            await query.answer("Действие уже завершилось или истекло.", show_alert=True)
            return
        async with draft.lock:
            if self.drafts.get(key) is not draft or draft.expires_at <= monotonic():
                await query.answer("Действие уже завершилось или истекло.", show_alert=True)
                return
            if revision != str(draft.revision) or query.data not in draft.buttons:
                await query.answer("Кнопки уже обновились.")
                return
            actor = player(query.from_user)
            try:
                self.authorize(draft, actor, action)
                if action == "cancel":
                    text = "Действие отменено."
                elif action == "finish":
                    text = await self.finish(draft)
                elif action == "join":
                    stock = await self.game.database.inventory(draft.chat_id, actor.user_id)
                    if sum(stock.values()) < 2:
                        raise GameError("Для дуэли нужны грязнулька на ставку и ещё одна на бой.")
                    draft.other = actor
                    draft.move("duel_second")
                elif action.startswith("pick-"):
                    await self.choose(draft, actor, action[5:])
                elif action.startswith("page-") and action[5:].isdecimal():
                    draft.page = int(action[5:])
                elif action == "undo" and draft.selected:
                    draft.selected.pop()
                else:
                    raise GameError("Эта кнопка больше недоступна.")
            except GameError as error:
                await query.answer(str(error), show_alert=True)
                return
            if action in {"cancel", "finish"}:
                self.drafts.pop(key)
                markup = None
            else:
                draft.revision += 1
                text, markup = await self.render(draft)
                draft.remember_buttons(markup)
            await query.answer()
            await query.message.edit_text(text, reply_markup=markup)


def build_game_router(game: Game) -> Router:
    router = Router(name="game")
    router.message.filter(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}), F.from_user, ~F.from_user.is_bot)
    workflow = GameRouter(game)

    @router.message(Command("loot"))
    async def loot(message: Message) -> None:
        code, result = await game.draw(message.chat.id, player(message.from_user))
        if code is None:
            minutes, seconds = divmod(result, 60)
            await message.reply(f"Следующая попытка через {minutes}:{seconds:02d}.")
        else:
            await message.reply(f"🎲 Выпала {item(code)}. Копий в коллекции: {result}.")

    @router.message(Command("stats"))
    async def stats(message: Message) -> None:
        owner = reply_target(message) or player(message.from_user)
        stock = await game.database.inventory(message.chat.id, owner.user_id)
        text, markup = profile(owner, stock, 0)
        await message.reply(text, reply_markup=markup)

    @router.callback_query(F.data.regexp(r"^stats:\d+:\d+$"))
    async def stats_page(query: CallbackQuery) -> None:
        if not isinstance(query.message, Message):
            await query.answer()
            return
        _, user, page = query.data.split(":")
        owner = await game.database.player(query.message.chat.id, int(user))
        if owner is None:
            await query.answer("Коллекция недоступна.", show_alert=True)
            return
        stock = await game.database.inventory(query.message.chat.id, owner.user_id)
        text, markup = profile(owner, stock, int(page))
        await query.answer()
        if text != query.message.html_text or markup != query.message.reply_markup:
            await query.message.edit_text(text, reply_markup=markup)

    @router.callback_query(F.data.regexp(r"^raid:\d+$"))
    async def raid(query: CallbackQuery) -> None:
        if not isinstance(query.message, Message):
            await query.answer()
            return
        user_id = int(query.data.split(":")[1])
        actor = player(query.from_user)
        if actor.user_id == user_id:
            await query.answer("Выбери коллекцию другого игрока.", show_alert=True)
            return
        chat_id = query.message.chat.id
        target = await game.database.player(chat_id, user_id)
        if target is None or not await game.database.inventory(chat_id, user_id):
            await query.answer("У игрока пока нет грязнулек.", show_alert=True)
            return
        if not await game.database.inventory(chat_id, actor.user_id):
            await query.answer("Сначала выбей свою грязнульку через /loot.", show_alert=True)
            return
        await query.answer()
        await workflow.open(query.message, Draft(chat_id, actor, "raid_target", target))

    @router.message(Command("exchange"))
    async def exchange(message: Message) -> None:
        actor = player(message.from_user)
        if not await game.database.inventory(message.chat.id, actor.user_id):
            await message.reply("Коллекция пока пуста. Первый дроп — /loot.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "exchange"))

    @router.message(Command("duel"))
    async def duel(message: Message) -> None:
        actor = player(message.from_user)
        target = reply_target(message)
        if message.reply_to_message and (target is None or target.user_id == actor.user_id):
            await message.reply("Ответь на сообщение другого игрока или брось открытый вызов командой /duel.")
            return
        stock = await game.database.inventory(message.chat.id, actor.user_id)
        if sum(stock.values()) < 2:
            await message.reply("Для дуэли нужны грязнулька на ставку и ещё одна на бой.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "duel_first", target))

    @router.message(Command("top"))
    async def top(message: Message) -> None:
        await message.reply(ranking(await game.database.top(message.chat.id)))

    router.callback_query(F.data.regexp(r"^play:[\w-]+:\d+:[\w-]+$"))(workflow.handle)
    return router
