import random
from collections import Counter
from collections.abc import Iterable, Mapping
from time import time

from app.catalog import COUNTRIES, GOLD, TRINKETS
from app.mechanics import (
    AGGRESSOR_DECAY,
    CASINO_BANK_SIZE,
    CASINO_COOLDOWN,
    CASINO_MAX_STAKE,
    CASINO_MIN_STAKE,
    RAID_DAILY_LIMIT,
    REMOVAL_POINTS,
    THEFT_CAPACITY,
    THEFT_CREW_LIMIT,
    THEFT_REFILL,
    RaidLocation,
    game_day,
    refill_attempts,
)
from app.models import Attempts, CasinoOutcome, CasinoResult, Duel, Modifier, Player, Progress, Theft
from app.repositories.database import Database

DRAW_COOLDOWN = 20 * 60
EXCHANGE_LIMIT = 10


class GameError(ValueError):
    pass


def win_chance(strength: int, opponent: int, maximum: float = 0.85) -> float:
    if strength + opponent == 0:
        return 0.5
    return min(maximum, max(0.15, strength / (strength + opponent)))


def theft_chance(target: str, crew: tuple[str, ...]) -> float:
    if GOLD in crew:
        return 0.9
    strength = sum(TRINKETS[code].points for code in crew)
    return win_chance(strength, TRINKETS[target].points, maximum=0.8)


def require_copies(stock: dict[str, int], copies: Iterable[str] | Mapping[str, int]) -> None:
    if any(stock.get(code, 0) < amount for code, amount in Counter(copies).items()):
        raise GameError("Выбранных грязнулек уже нет в коллекции в нужном количестве.")


def spend_attempts(progress: Progress, cost: int, now: int) -> None:
    refill_attempts(progress, now)
    if progress.attempts < cost:
        raise GameError(f"Нужно попыток кражи: {cost}, доступно: {progress.attempts}/{THEFT_CAPACITY}.")
    progress.attempts -= cost
    if not progress.refill_at:
        progress.refill_at = now + THEFT_REFILL


class Game:
    def __init__(self, database: Database, rng: random.Random | None = None) -> None:
        self.database = database
        self.rng = rng if rng is not None else random.Random()

    async def draw(self, chat_id: int, player: Player) -> tuple[str | None, int]:
        async with self.database.write(chat_id) as chat:
            now = int(time())
            await chat.close_season_if_due(now)
            wait = await chat.begin_draw(player, now, DRAW_COOLDOWN)
            if wait:
                return None, wait
            code = self.rng.choice(tuple(COUNTRIES))
            await chat.change(player.user_id, code, 1)
            return code, (await chat.inventory(player.user_id))[code]

    async def player_status(self, chat_id: int, user_id: int) -> tuple[Attempts, tuple[Modifier, ...]]:
        now = int(time())
        progress = await self.database.progress(chat_id, user_id)
        refill_attempts(progress, now)
        wait = progress.refill_at - now if progress.refill_at else 0
        return Attempts(progress.attempts, wait), progress.modifiers(now)

    def theft_losses(
        self, crew: tuple[str, ...], stolen: bool, aggressor: bool
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        gold = (GOLD,) * crew.count(GOLD)
        others = tuple(code for code in crew if code != GOLD)
        if not others:
            return gold, ()
        if stolen:
            death, capture = (0.50, 0.15) if aggressor else (0.35, 0)
        else:
            death, capture = (0.78, 0.10) if aggressor else (0.75, 0.10)
        roll = self.rng.random()
        if roll >= death + capture:
            return gold, ()
        affected = tuple(self.rng.sample(others, self.rng.randint(1, len(others))))
        if roll < capture:
            return gold, affected
        return gold + affected, ()

    def update_aggressor(self, progress: Progress, now: int, accepted: bool) -> bool:
        if not accepted or progress.aggressor_until > now:
            progress.theft_streak = 0
            progress.last_theft = now
            return False
        decay = (now - progress.last_theft) // AGGRESSOR_DECAY
        progress.theft_streak = max(0, progress.theft_streak - decay) + 1
        progress.last_theft = now
        if progress.theft_streak < 4:
            return False
        chance = min(0.35, (10 + 4 * (progress.theft_streak - 4)) / 100)
        if self.rng.random() >= chance:
            return False
        progress.aggressor_until = game_day(now)[1]
        progress.theft_streak = 0
        return True

    async def steal(
        self, chat_id: int, attacker: Player, victim_id: int, target: str, crew: tuple[str, ...]
    ) -> Theft:
        if attacker.user_id == victim_id or not 1 <= len(crew) <= THEFT_CREW_LIMIT:
            raise GameError("На кражу у другого игрока нужно отправить от одной до трёх грязнулек.")
        async with self.database.write(chat_id) as chat:
            now = int(time())
            await chat.close_season_if_due(now)
            require_copies(await chat.inventory(attacker.user_id), crew)
            require_copies(await chat.inventory(victim_id), (target,))
            progress = await chat.progress(attacker.user_id)
            spend_attempts(progress, 1, now)
            chance = theft_chance(target, crew)
            stolen = self.rng.random() < chance
            losses, captured = self.theft_losses(crew, stolen, progress.aggressor_until > now)
            qualified = stolen or not (losses or captured)
            became_aggressor = self.update_aggressor(progress, now, qualified)
            await chat.register(attacker)
            for code, quantity in Counter(losses + captured).items():
                await chat.change(attacker.user_id, code, -quantity)
            for code, quantity in Counter(captured).items():
                await chat.change(victim_id, code, quantity)
            if stolen:
                await chat.change(victim_id, target, -1)
                await chat.change(attacker.user_id, target, 1)
            await chat.save_progress(attacker.user_id, progress)
            return Theft(stolen, losses, chance, captured, progress.attempts, became_aggressor)

    async def remaining_raids(self, chat_id: int) -> int:
        daily = await self.database.daily(chat_id, game_day(int(time()))[0])
        return RAID_DAILY_LIMIT - daily.raids

    async def start_raid(
        self, chat_id: int, location: RaidLocation, players: tuple[Player, ...]
    ) -> list[tuple[Player, tuple[str, ...]]]:
        if len({player.user_id for player in players}) != len(players) or len(players) < 2:
            raise GameError("Для рейда нужны инициатор и хотя бы один участник.")
        async with self.database.write(chat_id) as chat:
            now = int(time())
            day, _ = game_day(now)
            daily = await chat.daily(day)
            if daily.raids >= RAID_DAILY_LIMIT:
                raise GameError("Группа уже провела два рейда за сегодня.")
            states = []
            for player in players:
                progress = await chat.progress(player.user_id)
                try:
                    spend_attempts(progress, location.cost, now)
                except GameError:
                    raise GameError(f"У игрока «{player.display_name[:50]}» не хватает попыток кражи.") from None
                states.append((player, progress))
            await chat.ensure_chat(now)
            await chat.close_season_if_due(now)
            rewards = []
            weights = [(entry.points / 100) ** location.weight_power for entry in COUNTRIES.values()]
            for player, progress in states:
                prizes = tuple(self.rng.choices(tuple(COUNTRIES), weights=weights, k=self.rng.randint(1, 8)))
                await chat.register(player)
                await chat.save_progress(player.user_id, progress)
                for code, count in Counter(prizes).items():
                    await chat.change(player.user_id, code, count)
                rewards.append((player, prizes))
            daily.raids += 1
            await chat.save_daily(day, daily)
            return rewards

    async def give(self, chat_id: int, sender: Player, recipient: Player, copies: Mapping[str, int]) -> None:
        if sender.user_id == recipient.user_id or not copies or any(count <= 0 for count in copies.values()):
            raise GameError("Выбери грязнульки, которые хочешь передать другому игроку.")
        async with self.database.write(chat_id) as chat:
            await chat.close_season_if_due(int(time()))
            require_copies(await chat.inventory(sender.user_id), copies)
            await chat.register(sender)
            await chat.register(recipient)
            for code, count in copies.items():
                await chat.change(sender.user_id, code, -count)
                await chat.change(recipient.user_id, code, count)

    async def casino_status(self, chat_id: int, user_id: int) -> tuple[int, int]:
        now = int(time())
        daily = await self.database.daily(chat_id, game_day(now)[0])
        progress = await self.database.progress(chat_id, user_id)
        bank_size = CASINO_BANK_SIZE if daily.bank is None else len(daily.bank)
        return bank_size, max(0, progress.casino_ready_at - now)

    async def casino(
        self, chat_id: int, player: Player, stake: tuple[str, ...], color: int
    ) -> CasinoResult:
        if not CASINO_MIN_STAKE <= len(stake) <= CASINO_MAX_STAKE or not 0 <= color < len(CasinoOutcome):
            raise GameError("Для игры выбери цвет и от двух до четырёх грязнулек.")
        async with self.database.write(chat_id) as chat:
            now = int(time())
            day, midnight = game_day(now)
            progress = await chat.progress(player.user_id)
            if progress.casino_ready_at > now:
                raise GameError("Казино доступно раз в час. Время до следующей игры показывает /casino.")
            daily = await chat.daily(day)
            if daily.bank == []:
                raise GameError("Банк пуст. Следующее пополнение в полночь по Москве.")
            await chat.close_season_if_due(now)
            require_copies(await chat.inventory(player.user_id), stake)
            if daily.bank is None:
                daily.bank = self.rng.choices(tuple(COUNTRIES), k=CASINO_BANK_SIZE)
            outcomes = list(CasinoOutcome)
            self.rng.shuffle(outcomes)
            outcome = outcomes[color]
            won, lost = (), ()
            if outcome == CasinoOutcome.WIN:
                won = tuple(daily.bank.pop() for _ in range(min(len(stake), len(daily.bank))))
            elif outcome == CasinoOutcome.LOSE_ONE:
                lost = (self.rng.choice(stake),)
            elif outcome == CasinoOutcome.LOSE_ALL:
                lost = stake
            await chat.register(player)
            for code, count in Counter(won).items():
                await chat.change(player.user_id, code, count)
            for code, count in Counter(lost).items():
                await chat.change(player.user_id, code, -count)

            bonus, extra_losses = (), ()
            became_ludik = False
            if progress.ludik_until > now:
                if self.rng.random() < 0.25:
                    if won:
                        bonus = tuple(self.rng.choices(tuple(COUNTRIES), k=self.rng.randint(1, 5)))
                    else:
                        stock = await chat.inventory(player.user_id)
                        maximum = min(sum(stock.values()), 5)
                        if maximum:
                            extra_losses = tuple(self.rng.sample(
                                tuple(stock), self.rng.randint(1, maximum), counts=tuple(stock.values()),
                            ))
            else:
                progress.casino_streak = progress.casino_streak + 1 if won else 0
                if progress.casino_streak >= 3 and self.rng.random() < 0.20:
                    progress.ludik_until = midnight
                    progress.casino_streak = 0
                    became_ludik = True
            for code, count in Counter(bonus).items():
                await chat.change(player.user_id, code, count)
            for code, count in Counter(extra_losses).items():
                await chat.change(player.user_id, code, -count)
            progress.casino_ready_at = now + CASINO_COOLDOWN
            await chat.save_daily(day, daily)
            await chat.save_progress(player.user_id, progress)
            return CasinoResult(outcome, won, lost, len(daily.bank), bonus, extra_losses, became_ludik)

    async def remove_modifier(
        self, chat_id: int, player: Player, modifier: Modifier, copies: Mapping[str, int],
    ) -> None:
        if not copies or any(count <= 0 for count in copies.values()):
            raise GameError("Выбери грязнульки для жертвы.")
        async with self.database.write(chat_id) as chat:
            now = int(time())
            progress = await chat.progress(player.user_id)
            if modifier not in progress.modifiers(now):
                raise GameError("Этот модификатор уже снят или истёк.")
            await chat.close_season_if_due(now)
            require_copies(await chat.inventory(player.user_id), copies)
            if sum(TRINKETS[code].points * count for code, count in copies.items()) < REMOVAL_POINTS:
                raise GameError(f"Для снятия модификатора нужна жертва на {REMOVAL_POINTS} баллов.")
            for code, count in copies.items():
                await chat.change(player.user_id, code, -count)
            if modifier == Modifier.AGGRESSOR:
                progress.aggressor_until = 0
                progress.theft_streak = 0
            else:
                progress.ludik_until = 0
                progress.casino_streak = 0
            await chat.save_progress(player.user_id, progress)

    async def exchange(self, chat_id: int, player: Player, offers: tuple[str, ...]) -> tuple[str, ...]:
        if not 1 <= len(offers) <= EXCHANGE_LIMIT:
            raise GameError("Для обмена выбери от одной до десяти грязнулек.")
        async with self.database.write(chat_id) as chat:
            await chat.close_season_if_due(int(time()))
            stock = await chat.inventory(player.user_id)
            require_copies(stock, offers)
            missing = [code for code in COUNTRIES if code not in stock]
            if not missing:
                raise GameError("Все страны уже собраны.")
            average = sum(TRINKETS[code].points for code in offers) / len(offers)
            stronger = [code for code in missing if TRINKETS[code].points > average]
            if not stronger:
                raise GameError("Среди недостающих стран нет награды сильнее среднего балла обмена. Выбери другие копии.")
            first = self.rng.choice(stronger)
            rewards = [first]
            if len(missing) > 1 and self.rng.random() < 0.08 * len(offers):
                second_choices = [code for code in missing if code != first]
                rewards.append(self.rng.choice(second_choices))
            await chat.register(player)
            for code in offers:
                await chat.change(player.user_id, code, -1)
            for code in rewards:
                await chat.change(player.user_id, code, 1)
            return tuple(rewards)

    def fighter(self, stock: dict[str, int], stake: str) -> str:
        reserve = stock.copy()
        reserve[stake] -= 1
        if sum(reserve.values()) == 0:
            raise GameError("Для дуэли каждому нужна одна грязнулька на ставку и ещё одна на бой.")
        return self.rng.choices(tuple(reserve), weights=tuple(reserve.values()))[0]

    async def duel(
        self, chat_id: int, challenger: Player, opponent: Player, stakes: tuple[str, str]
    ) -> Duel:
        if challenger.user_id == opponent.user_id:
            raise GameError("С собой драться нельзя.")
        async with self.database.write(chat_id) as chat:
            await chat.close_season_if_due(int(time()))
            challenger_stock = await chat.inventory(challenger.user_id)
            opponent_stock = await chat.inventory(opponent.user_id)
            require_copies(challenger_stock, (stakes[0],))
            require_copies(opponent_stock, (stakes[1],))
            first = self.fighter(challenger_stock, stakes[0])
            second = self.fighter(opponent_stock, stakes[1])
            chance = win_chance(TRINKETS[first].points, TRINKETS[second].points)
            if self.rng.random() < chance:
                winner, loser, fighter, stake = challenger, opponent, second, stakes[1]
            else:
                winner, loser, fighter, stake = opponent, challenger, first, stakes[0]
            await chat.register(challenger)
            await chat.register(opponent)
            await chat.change(loser.user_id, fighter, -1)
            await chat.change(loser.user_id, stake, -1)
            await chat.change(winner.user_id, stake, 1)
            return Duel(winner.user_id, first, second, stake, chance)
