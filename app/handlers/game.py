import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from re import fullmatch
from secrets import token_urlsafe
from time import monotonic

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from app.catalog import COUNTRIES, GOLD, TRINKETS
from app.mechanics import (
    CASINO_COLORS,
    CASINO_MAX_STAKE,
    CASINO_MIN_STAKE,
    REMOVAL_POINTS,
    THEFT_CAPACITY,
    THEFT_CREW_LIMIT,
)
from app.models import Attempts, CasinoOutcome, Modifier, Player
from app.services.game import EXCHANGE_LIMIT, Game, GameError, theft_chance
from app.texts.game import item, items, ranking, wait_time

PAGE_SIZE = 8
DRAFT_SECONDS = 10 * 60
STATS_SECONDS = 60
ATTACK_SECONDS = 60

logger = logging.getLogger(__name__)


class StatsCleanup:
    def __init__(self) -> None:
        self.tasks: dict[tuple[int, int], asyncio.Task[None]] = {}

    def track(self, message: Message) -> None:
        key = (message.chat.id, message.message_id)
        previous = self.tasks.get(key)
        if previous:
            previous.cancel()
        self.tasks[key] = asyncio.create_task(self._expire(message, key))

    async def _expire(self, message: Message, key: tuple[int, int]) -> None:
        try:
            await asyncio.sleep(STATS_SECONDS)
            await self._delete(message)
        finally:
            if self.tasks.get(key) is asyncio.current_task():
                self.tasks.pop(key, None)

    async def _delete(self, message: Message) -> None:
        try:
            await message.delete()
        except TelegramAPIError:
            logger.debug("Could not delete stats message %s in chat %s", message.message_id, message.chat.id)

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()


def player(user: User) -> Player:
    return Player(user.id, user.full_name, user.username)


def reply_target(message: Message) -> Player | None:
    if message.reply_to_message and message.reply_to_message.from_user:
        user = message.reply_to_message.from_user
        if not user.is_bot:
            return player(user)
    return None


def username_argument(command: CommandObject) -> str | None:
    if not command.args:
        return None
    argument = command.args.strip()
    if not fullmatch(r"@[A-Za-z0-9_]{1,32}", argument):
        raise ValueError("Укажи одного игрока в формате @username.")
    return argument[1:].casefold()


async def player_by_username(bot: Bot, game: Game, chat_id: int, username: str) -> Player | None:
    for candidate in await game.database.username_candidates(chat_id, username):
        try:
            member = await bot.get_chat_member(chat_id, candidate.user_id)
        except TelegramAPIError:
            continue
        current = player(member.user)
        if (current.username or "").casefold() != candidate.username:
            await game.database.register_player(chat_id, current)
        active = member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
        } or (member.status == ChatMemberStatus.RESTRICTED and member.is_member)
        if active and current.username and current.username.casefold() == username:
            return current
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


def profile(
    owner: Player, stock: dict[str, int], page: int, attempts: Attempts, modifiers: tuple[Modifier, ...]
) -> tuple[str, InlineKeyboardMarkup | None]:
    entries, page, last_page = inventory_page(stock, page)
    country_count = len(stock.keys() & COUNTRIES.keys())
    lines = [
        f"<b>{escape(owner.display_name)}</b>",
        f"Страны: {country_count}/{len(COUNTRIES)} · копии: {sum(stock.values())}",
        f"Попытки кражи: {attempts.remaining}/{THEFT_CAPACITY}"
        + (f" · +1 через {wait_time(attempts.wait)}" if attempts.wait else " · полный запас"),
        f"Модификаторы: {', '.join(modifiers) if modifiers else 'нет'}",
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
    return "\n".join(lines), keyboard([nav] if nav else [])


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
    picks: list[tuple[str, int]] = field(default_factory=list)
    first_stake: str | None = None
    second_stake: str | None = None
    modifiers: tuple[Modifier, ...] = ()
    modifier: Modifier | None = None
    message_id: int | None = None
    buttons: set[str] = field(default_factory=set)
    expires_at: float = field(default_factory=lambda: monotonic() + DRAFT_SECONDS)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def callback(self, action: str) -> str:
        return f"play:{self.key}:{self.revision}:{action}"

    @property
    def selected(self) -> Counter[str]:
        selection: Counter[str] = Counter()
        for code, count in self.picks:
            selection[code] += count
        return selection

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
        self.attack_tasks: dict[str, asyncio.Task[None]] = {}

    def track_attack(self, draft: Draft, message: Message) -> None:
        previous = self.attack_tasks.get(draft.key)
        if previous:
            previous.cancel()
        draft.expires_at = monotonic() + ATTACK_SECONDS
        self.attack_tasks[draft.key] = asyncio.create_task(self._expire_attack(draft, message))

    async def _expire_attack(self, draft: Draft, message: Message) -> None:
        try:
            await asyncio.sleep(ATTACK_SECONDS)
            async with draft.lock:
                if self.drafts.get(draft.key) is not draft:
                    return
                self.drafts.pop(draft.key)
            try:
                await message.delete()
            except TelegramAPIError:
                logger.debug("Could not delete attack message %s in chat %s", message.message_id, message.chat.id)
        finally:
            if self.attack_tasks.get(draft.key) is asyncio.current_task():
                self.attack_tasks.pop(draft.key, None)

    async def shutdown(self) -> None:
        tasks = list(self.attack_tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.attack_tasks.clear()

    async def open(self, message: Message, draft: Draft) -> None:
        now = monotonic()
        expired_keys = [
            key for key, active in self.drafts.items()
            if active.expires_at <= now and not active.phase.startswith("theft_")
        ]
        for key in expired_keys:
            self.drafts.pop(key, None)
        text, markup = await self.render(draft)
        draft.remember_buttons(markup)
        self.drafts[draft.key] = draft
        try:
            sent = await message.answer(text, reply_markup=markup)
            draft.message_id = sent.message_id
            if draft.phase.startswith("theft_"):
                self.track_attack(draft, sent)
        except Exception:
            self.drafts.pop(draft.key, None)
            raise

    async def select(
        self, draft: Draft, title: str, user_id: int, confirm: tuple[str, str] | None = ("Подтвердить", "finish")
    ) -> tuple[str, InlineKeyboardMarkup | None]:
        stock = await self.game.database.inventory(draft.chat_id, user_id)
        picked = draft.selected
        stock = {code: count - picked[code] for code, count in stock.items() if count > picked[code]}
        entries, page, last_page = inventory_page(stock, draft.page)
        rows = []
        for code, count in entries:
            row = [button(item(code, count), draft.callback(f"pick-{code}"))]
            if draft.phase == "give" and count > 1:
                row.append(button(f"Все {count}", draft.callback(f"all-{code}")))
            rows.append(row)
        nav = pagination(page, last_page, lambda number: draft.callback(f"page-{number}"))
        if nav:
            rows.append(nav)
        if picked:
            controls = [button("Убрать последнее", draft.callback("undo"))]
            if confirm:
                label, action = confirm
                controls.append(button(label, draft.callback(action)))
            rows.append(controls)
        rows.append([button("Отмена", draft.callback("cancel"))])
        if last_page:
            title += f"\nСтраница {page + 1}/{last_page + 1}"
        if not entries:
            title += "\nСвободных копий больше нет."
        return title, keyboard(rows)

    async def render(self, draft: Draft) -> tuple[str, InlineKeyboardMarkup | None]:
        owner = escape(draft.owner.display_name)
        other = escape(draft.other.display_name) if draft.other else ""
        selected = draft.selected
        if draft.phase == "theft_target":
            return await self.select(draft, f"🕵️ {owner}, выбери цель у {other}.", draft.other.user_id)
        if draft.phase == "theft_crew":
            title = f"🕵️ Цель — {item(draft.target)}.\n{owner}, выбери отряд до {THEFT_CREW_LIMIT} копий."
            if selected:
                chance = theft_chance(draft.target, tuple(selected.elements()))
                title += f"\nШанс кражи: {chance:.0%}"
                if GOLD in selected:
                    title += "\nВсё золото в отряде погибнет."
                title += f"\nВыбрано {selected.total()}/{THEFT_CREW_LIMIT}:\n{items(selected)}"
            return await self.select(draft, title, draft.owner.user_id)
        if draft.phase == "exchange":
            title = (
                f"🔄 {owner}, выбери от 1 до {EXCHANGE_LIMIT} копий для обмена. "
                "Каждая добавляет 8% к шансу второй страны."
            )
            if selected:
                title += f"\nВыбрано {selected.total()}/{EXCHANGE_LIMIT}:\n{items(selected)}"
            return await self.select(draft, title, draft.owner.user_id, ("Подтвердить обмен", "finish"))
        if draft.phase == "give":
            title = f"🎁 {owner}, выбери, что передать игроку {other}."
            if selected:
                title += f"\nВыбрано {selected.total()} копий:\n{items(selected)}"
            return await self.select(draft, title, draft.owner.user_id)
        if draft.phase == "casino_bet":
            bank, _ = await self.game.casino_status(draft.chat_id, draft.owner.user_id)
            title = f"🎰 {owner}, выбери от 2 до 4 копий для ставки. В банке: {bank}."
            if selected:
                title += f"\nВыбрано {selected.total()}/{CASINO_MAX_STAKE}:\n{items(selected)}"
            confirm = ("Выбрать цвет", "choose-color") if selected.total() >= CASINO_MIN_STAKE else None
            return await self.select(draft, title, draft.owner.user_id, confirm)
        if draft.phase == "casino_color":
            return (
                f"🎰 {owner}, выбери цвет. Твоя ставка:\n{items(selected)}",
                keyboard([
                    [button(color, draft.callback(f"color-{index}")) for index, color in enumerate(CASINO_COLORS)],
                    [button("Изменить ставку", draft.callback("back")), button("Отмена", draft.callback("cancel"))],
                ]),
            )
        if draft.phase == "modifier":
            return (
                f"{owner}, какой модификатор снять?",
                keyboard([
                    [button(modifier, draft.callback(f"modifier-{index}"))]
                    for index, modifier in enumerate(draft.modifiers)
                ] + [[button("Отмена", draft.callback("cancel"))]]),
            )
        if draft.phase == "sacrifice":
            points = sum(TRINKETS[code].points * count for code, count in selected.items())
            title = f"🔥 {owner}, выбери жертву для снятия «{draft.modifier}». Баллы: {points}/{REMOVAL_POINTS}."
            if selected:
                title += f"\nЖертва: {items(selected)}"
            confirm = ("Снять модификатор", "finish") if points >= REMOVAL_POINTS else None
            return await self.select(draft, title, draft.owner.user_id, confirm)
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

    async def choose(self, draft: Draft, actor: Player, code: str, all_copies: bool = False) -> None:
        user_id = draft.other.user_id if draft.phase == "theft_target" else actor.user_id
        stock = await self.game.database.inventory(draft.chat_id, user_id)
        selection = draft.selected
        available = stock.get(code, 0) - selection[code]
        if available <= 0:
            raise GameError("Этой копии уже нет в коллекции.")
        if draft.phase == "theft_target":
            draft.target = code
            draft.move("theft_crew")
        elif draft.phase in {"theft_crew", "exchange", "casino_bet"}:
            limits = {"theft_crew": THEFT_CREW_LIMIT, "exchange": EXCHANGE_LIMIT, "casino_bet": CASINO_MAX_STAKE}
            limit = limits[draft.phase]
            if selection.total() >= limit:
                raise GameError(f"Уже выбрано максимальное число копий ({limit}).")
            draft.picks.append((code, 1))
        elif draft.phase in {"give", "sacrifice"}:
            draft.picks.append((code, available if all_copies else 1))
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
        selected = draft.selected
        if draft.phase == "theft_crew":
            result = await self.game.steal(
                draft.chat_id, draft.owner, draft.other.user_id, draft.target, tuple(selected.elements())
            )
            header = f"🕵️ {escape(draft.owner.display_name)} → {escape(draft.other.display_name)}\n"
            if result.stolen:
                text = f"Кража удалась. Добыча: {item(draft.target)}."
            else:
                text = f"Кража провалилась. {item(draft.target)} осталась у владельца."
            if result.losses:
                text += f"\nПогибли: {items(result.losses)}."
            if result.captured:
                text += f"\nПерешли к защитнику: {items(result.captured)}."
            if result.became_aggressor:
                text += "\nМодификатор «Агрессор» действует до полуночи по Москве."
            return f"{header}{text}\nШанс кражи был {result.chance:.0%}. Попыток: {result.attempts}/{THEFT_CAPACITY}."
        if draft.phase == "exchange":
            rewards = await self.game.exchange(draft.chat_id, draft.owner, tuple(selected.elements()))
            return (
                f"🔄 Обмен игрока {escape(draft.owner.display_name)}\n\n"
                f"<b>Отдано</b>\n{items(selected)}\n\n"
                f"<b>Получено</b>\n{items(rewards)}"
            )
        if draft.phase == "give":
            await self.game.give(draft.chat_id, draft.owner, draft.other, selected)
            return (
                f"🎁 {escape(draft.owner.display_name)} → {escape(draft.other.display_name)}\n"
                f"Передано {selected.total()} копий: {items(selected)}."
            )
        if draft.phase == "sacrifice":
            await self.game.remove_modifier(draft.chat_id, draft.owner, draft.modifier, selected)
            return f"🔥 {escape(draft.owner.display_name)} снимает «{draft.modifier}». Жертва: {items(selected)}."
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

    async def casino_result(self, draft: Draft, color: int) -> str:
        result = await self.game.casino(draft.chat_id, draft.owner, tuple(draft.selected.elements()), color)
        lines = [f"🎰 {escape(draft.owner.display_name)} · {CASINO_COLORS[color]}"]
        if result.won:
            lines.append(f"Выигрыш: {items(result.won)}.")
        elif result.outcome == CasinoOutcome.NOTHING:
            lines.append("Ставка осталась у тебя.")
        else:
            lines.append(f"Сгорели: {items(result.lost)}.")
        if result.ludik_bonus:
            lines.append(f"Бонус «Лудика»: {items(result.ludik_bonus)}.")
        if result.ludik_losses:
            lines.append(f"«Лудик» забрал из коллекции: {items(result.ludik_losses)}.")
        if result.became_ludik:
            lines.append("Модификатор «Лудик» действует до полуночи по Москве.")
        lines.append(f"В банке осталось {result.bank_remaining}. Следующая игра через час.")
        return "\n".join(lines)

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
            completed = action in {"cancel", "finish"} or action.startswith("color-")
            try:
                self.authorize(draft, actor, action)
                if draft.phase.startswith("theft_"):
                    self.track_attack(draft, query.message)
                if action == "cancel":
                    text = "Действие отменено."
                elif action == "finish":
                    text = await self.finish(draft)
                elif action.startswith("color-"):
                    text = await self.casino_result(draft, int(action[6:]))
                elif action == "choose-color":
                    draft.move("casino_color")
                elif action == "back":
                    draft.move("casino_bet")
                elif action.startswith("modifier-"):
                    draft.modifier = draft.modifiers[int(action[9:])]
                    draft.move("sacrifice")
                elif action == "join":
                    stock = await self.game.database.inventory(draft.chat_id, actor.user_id)
                    if sum(stock.values()) < 2:
                        raise GameError("Для дуэли нужны грязнулька на ставку и ещё одна на бой.")
                    draft.other = actor
                    draft.move("duel_second")
                elif action.startswith("pick-"):
                    await self.choose(draft, actor, action[5:])
                elif action.startswith("all-"):
                    await self.choose(draft, actor, action[4:], all_copies=True)
                elif action.startswith("page-") and action[5:].isdecimal():
                    draft.page = int(action[5:])
                elif action == "undo" and draft.picks:
                    draft.picks.pop()
                else:
                    raise GameError("Эта кнопка больше недоступна.")
            except GameError as error:
                await query.answer(str(error), show_alert=True)
                return
            if completed:
                self.drafts.pop(key)
                task = self.attack_tasks.pop(key, None)
                if task:
                    task.cancel()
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
    stats_cleanup = StatsCleanup()

    @router.message(Command("loot"))
    async def loot(message: Message) -> None:
        code, result = await game.draw(message.chat.id, player(message.from_user))
        if code is None:
            await message.answer(f"Следующая попытка через {wait_time(result)}.")
        else:
            await message.answer(f"🎲 Выпала {item(code)}. Копий в коллекции: {result}.")

    @router.message(Command("stats"))
    async def stats(message: Message, command: CommandObject, bot: Bot) -> None:
        actor = player(message.from_user)
        await game.database.register_player(message.chat.id, actor)
        try:
            username = username_argument(command)
        except ValueError as error:
            await message.answer(str(error))
            return
        if username:
            owner = await player_by_username(bot, game, message.chat.id, username)
            if owner is None:
                await message.answer("Игрок с таким @username не найден или ник не удалось проверить. Ответь /stats на его сообщение.")
                return
        else:
            owner = reply_target(message) or actor
            if owner.user_id != actor.user_id:
                await game.database.register_player(message.chat.id, owner)
        stock = await game.database.inventory(message.chat.id, owner.user_id)
        attempts, modifiers = await game.player_status(message.chat.id, owner.user_id)
        text, markup = profile(owner, stock, 0, attempts, modifiers)
        sent = await message.answer(text, reply_markup=markup)
        stats_cleanup.track(sent)

    @router.callback_query(F.data.regexp(r"^stats:\d+:\d+$"))
    async def stats_page(query: CallbackQuery) -> None:
        if not isinstance(query.message, Message):
            await query.answer()
            return
        stats_cleanup.track(query.message)
        _, user, page = query.data.split(":")
        owner = await game.database.player(query.message.chat.id, int(user))
        if owner is None:
            await query.answer("Коллекция недоступна.", show_alert=True)
            return
        stock = await game.database.inventory(query.message.chat.id, owner.user_id)
        attempts, modifiers = await game.player_status(query.message.chat.id, owner.user_id)
        text, markup = profile(owner, stock, int(page), attempts, modifiers)
        await query.answer()
        if text != query.message.html_text or markup != query.message.reply_markup:
            try:
                await query.message.edit_text(text, reply_markup=markup)
            except TelegramAPIError:
                logger.debug("Could not update stats message %s in chat %s", query.message.message_id, query.message.chat.id)

    @router.message(Command("attack"))
    async def attack(message: Message, command: CommandObject, bot: Bot) -> None:
        actor = player(message.from_user)
        await game.database.register_player(message.chat.id, actor)
        try:
            username = username_argument(command)
        except ValueError as error:
            await message.answer(str(error))
            return
        if username:
            target = await player_by_username(bot, game, message.chat.id, username)
            if target is None:
                await message.answer("Игрок с таким @username не найден или ник не удалось проверить. Ответь /attack на его сообщение.")
                return
        else:
            target = reply_target(message)
            if target is None:
                await message.answer(
                    "Выбери игрока, которого хочешь атаковать: напиши /attack @username "
                    "или ответь командой /attack на его сообщение."
                )
                return
            await game.database.register_player(message.chat.id, target)
        if actor.user_id == target.user_id:
            await message.answer("Нельзя атаковать себя.")
            return
        chat_id = message.chat.id
        if not await game.database.inventory(chat_id, target.user_id):
            await message.answer("У игрока пока нет грязнулек.")
            return
        if not await game.database.inventory(chat_id, actor.user_id):
            await message.answer("Сначала выбей свою грязнульку через /loot.")
            return
        attempts, _ = await game.player_status(chat_id, actor.user_id)
        if not attempts.remaining:
            await message.answer(f"Попыток кражи нет. +1 через {wait_time(attempts.wait)}.")
            return
        await workflow.open(message, Draft(chat_id, actor, "theft_target", target))

    @router.message(Command("give"))
    async def give(message: Message) -> None:
        actor = player(message.from_user)
        target = reply_target(message)
        if target is None or target.user_id == actor.user_id:
            await message.answer("Ответь командой /give на сообщение игрока, которому хочешь передать грязнулек.")
            return
        if not await game.database.inventory(message.chat.id, actor.user_id):
            await message.answer("Коллекция пока пуста. Первый дроп — /loot.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "give", target))

    @router.message(Command("casino"))
    async def casino(message: Message) -> None:
        actor = player(message.from_user)
        bank, wait = await game.casino_status(message.chat.id, actor.user_id)
        if not bank:
            await message.answer("Банк пуст. Следующее пополнение в полночь по Москве.")
            return
        if wait:
            await message.answer(f"Следующая игра через {wait_time(wait)}. В банке: {bank}.")
            return
        stock = await game.database.inventory(message.chat.id, actor.user_id)
        if sum(stock.values()) < CASINO_MIN_STAKE:
            await message.answer("Для ставки нужны хотя бы две грязнульки.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "casino_bet"))

    @router.message(Command("cleanse"))
    async def cleanse(message: Message) -> None:
        actor = player(message.from_user)
        _, modifiers = await game.player_status(message.chat.id, actor.user_id)
        if not modifiers:
            await message.answer("У тебя сейчас нет модификаторов.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "modifier", modifiers=modifiers))

    @router.message(Command("exchange"))
    async def exchange(message: Message) -> None:
        actor = player(message.from_user)
        if not await game.database.inventory(message.chat.id, actor.user_id):
            await message.answer("Для обмена нужна хотя бы одна грязнулька. Первый дроп — /loot.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "exchange"))

    @router.message(Command("duel"))
    async def duel(message: Message) -> None:
        actor = player(message.from_user)
        target = reply_target(message)
        if message.reply_to_message and (target is None or target.user_id == actor.user_id):
            await message.answer("Ответь на сообщение другого игрока или брось открытый вызов командой /duel.")
            return
        stock = await game.database.inventory(message.chat.id, actor.user_id)
        if sum(stock.values()) < 2:
            await message.answer("Для дуэли нужны грязнулька на ставку и ещё одна на бой.")
            return
        await workflow.open(message, Draft(message.chat.id, actor, "duel_first", target))

    @router.message(Command("top"))
    async def top(message: Message) -> None:
        await message.answer(ranking(await game.database.top(message.chat.id)))

    router.callback_query(F.data.regexp(r"^play:[\w-]+:\d+:[\w-]+$"))(workflow.handle)
    router.shutdown.register(stats_cleanup.shutdown)
    router.shutdown.register(workflow.shutdown)
    return router
