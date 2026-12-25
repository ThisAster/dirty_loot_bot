import asyncio
import logging
from dataclasses import dataclass, field
from html import escape
from time import monotonic

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.handlers.game import button, keyboard, player
from app.mechanics import RAID_DAILY_LIMIT, RAID_LOBBY_SECONDS, RAID_LOCATIONS, RaidLocation
from app.models import Player
from app.services.game import Game, GameError
from app.texts.game import items, wait_time

logger = logging.getLogger(__name__)


@dataclass
class Lobby:
    owner: Player
    message: Message | None = None
    location: RaidLocation | None = None
    deadline: float = 0
    timer: asyncio.Task | None = None
    players: dict[int, Player] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def render(self) -> tuple[str, InlineKeyboardMarkup]:
        names = [escape(participant.display_name[:70]) for participant in list(self.players.values())[:12]]
        if len(self.players) > len(names):
            names.append(f"и ещё {len(self.players) - len(names)}")
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [button("Присоединиться", "rg:join"), button("Выйти", "rg:leave")],
            [button("Начать", "rg:start"), button("Отмена", "rg:cancel")],
        ])
        text = (
            f"🗺 <b>Рейд · {self.location.name}</b>\n"
            f"Цена с каждого: {self.location.cost} попыток кражи при старте.\n"
            f"Лобби открыто 2 минуты. Участников: {len(self.players)}.\n"
            + ", ".join(names)
        )
        return text, markup


def raid_result_pages(location: RaidLocation, rewards: list[tuple[Player, tuple[str, ...]]]) -> list[str]:
    heading = f"🗺 <b>Рейд · {location.name}</b>\nУчастников: {len(rewards)}."
    pages = [heading]
    for participant, prizes in rewards:
        line = f"\n\n<b>{escape(participant.display_name[:70])}</b> · {len(prizes)} копий\n{items(prizes)}"
        if len(pages[-1]) + len(line) > 3500:
            pages.append(heading)
        pages[-1] += line
    return pages


class RaidLobbies:
    def __init__(self, game: Game) -> None:
        self.game = game
        self.open_lobbies: dict[int, Lobby] = {}

    def close(self, chat_id: int, lobby: Lobby) -> None:
        self.open_lobbies.pop(chat_id, None)
        if lobby.timer and lobby.timer is not asyncio.current_task():
            lobby.timer.cancel()

    async def expire(self, chat_id: int, lobby: Lobby) -> None:
        await asyncio.sleep(max(0, lobby.deadline - monotonic()))
        async with lobby.lock:
            if self.open_lobbies.get(chat_id) is not lobby:
                return
            self.close(chat_id, lobby)
            try:
                await lobby.message.edit_text("⏳ Рейд отменён. Время на сбор истекло.", reply_markup=None)
            except TelegramAPIError:
                logger.info("Could not update expired raid in chat %s", chat_id)

    def arm_timer(self, chat_id: int, lobby: Lobby) -> None:
        if lobby.timer:
            lobby.timer.cancel()
        lobby.deadline = monotonic() + RAID_LOBBY_SECONDS
        lobby.timer = asyncio.create_task(self.expire(chat_id, lobby))

    async def shutdown(self) -> None:
        timers = [lobby.timer for lobby in self.open_lobbies.values() if lobby.timer]
        for timer in timers:
            timer.cancel()
        await asyncio.gather(*timers, return_exceptions=True)
        self.open_lobbies.clear()

    async def choose_location(self, message: Message) -> None:
        chat_id = message.chat.id
        remaining = await self.game.remaining_raids(chat_id)
        if remaining <= 0:
            await message.answer("Группа уже провела два рейда. Счётчик обновится в полночь по Москве.")
            return
        if chat_id in self.open_lobbies:
            await message.answer("В группе уже открывается или собирается рейд.")
            return
        owner = player(message.from_user)
        lobby = Lobby(owner)
        self.open_lobbies[chat_id] = lobby
        try:
            rows = [
                [button(f"{location.name} · {location.cost}", f"rg:pick-{key}")]
                for key, location in RAID_LOCATIONS.items()
            ]
            rows.append([button("Отмена", "rg:cancel")])
            lobby.message = await message.answer(
                f"🗺 {escape(owner.display_name)}, выбери локацию. Рейдов сегодня: {remaining}/{RAID_DAILY_LIMIT}.\n"
                "Число у локации — цена в попытках кражи с каждого игрока.",
                reply_markup=keyboard(rows),
            )
        except (Exception, asyncio.CancelledError):
            self.close(chat_id, lobby)
            raise
        self.arm_timer(chat_id, lobby)

    async def check_cost(self, chat_id: int, actor: Player, location: RaidLocation) -> None:
        attempts, _ = await self.game.player_status(chat_id, actor.user_id)
        if attempts.remaining < location.cost:
            raise GameError(
                f"Нужно попыток кражи: {location.cost}, у тебя: {attempts.remaining}. "
                f"+1 через {wait_time(attempts.wait)}."
            )

    async def handle(self, query: CallbackQuery) -> None:
        if not isinstance(query.message, Message):
            await query.answer()
            return
        chat_id = query.message.chat.id
        lobby = self.open_lobbies.get(chat_id)
        if lobby is None or lobby.message is None or lobby.message.message_id != query.message.message_id:
            await query.answer("Рейд уже завершён или отменён.", show_alert=True)
            return
        async with lobby.lock:
            if self.open_lobbies.get(chat_id) is not lobby or monotonic() >= lobby.deadline:
                await query.answer("Рейд уже завершён или отменён.", show_alert=True)
                return
            try:
                await self.act(query, chat_id, lobby)
            except GameError as error:
                await query.answer(str(error), show_alert=True)

    async def act(self, query: CallbackQuery, chat_id: int, lobby: Lobby) -> None:
        action = query.data.split(":", 1)[1]
        actor = player(query.from_user)
        is_owner = actor.user_id == lobby.owner.user_id
        if (action in {"start", "cancel"} or action.startswith("pick-")) and not is_owner:
            raise GameError("Эта кнопка доступна инициатору рейда.")
        if action == "cancel":
            self.close(chat_id, lobby)
            await query.answer()
            await lobby.message.edit_text("Рейд отменён инициатором.", reply_markup=None)
            return
        if lobby.location is None:
            location = RAID_LOCATIONS.get(action.removeprefix("pick-"))
            if location is None:
                raise GameError("Сначала выбери локацию.")
            await self.check_cost(chat_id, actor, location)
            lobby.location = location
            lobby.players[actor.user_id] = actor
            self.arm_timer(chat_id, lobby)
        elif action == "join":
            if actor.user_id in lobby.players:
                raise GameError("Ты уже участвуешь в рейде.")
            await self.check_cost(chat_id, actor, lobby.location)
            lobby.players[actor.user_id] = actor
        elif action == "leave":
            if is_owner:
                raise GameError("Инициатор может отменить рейд кнопкой «Отмена».")
            if lobby.players.pop(actor.user_id, None) is None:
                raise GameError("Ты ещё не присоединился к рейду.")
        elif action == "start":
            rewards = await self.game.start_raid(chat_id, lobby.location, tuple(lobby.players.values()))
            self.close(chat_id, lobby)
            await query.answer()
            first, *other_pages = raid_result_pages(lobby.location, rewards)
            await lobby.message.edit_text(first, reply_markup=None)
            for text in other_pages:
                await lobby.message.reply(text)
            return
        else:
            raise GameError("Локация уже выбрана.")
        text, markup = lobby.render()
        await query.answer()
        await lobby.message.edit_text(text, reply_markup=markup)


def build_raid_router(game: Game) -> Router:
    router = Router(name="raid")
    router.message.filter(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}), F.from_user, ~F.from_user.is_bot)
    lobbies = RaidLobbies(game)
    router.message(Command("raid"))(lobbies.choose_location)
    router.callback_query(F.data.regexp(r"^rg:(?:pick-[a-z]+|join|leave|start|cancel)$"))(lobbies.handle)
    router.shutdown.register(lobbies.shutdown)
    return router
