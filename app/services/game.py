import random
from collections import Counter
from time import time

from app.catalog import COUNTRIES, GOLD, TRINKETS
from app.models import Duel, Player, Theft
from app.repositories.database import Database

DRAW_COOLDOWN = 20 * 60
RAID_LIMIT = 3
EXCHANGE_LIMIT = 10


class GameError(ValueError):
    pass


def win_chance(strength: int, opponent: int, maximum: float = 0.85) -> float:
    if strength + opponent == 0:
        return 0.5
    return min(maximum, max(0.15, strength / (strength + opponent)))


def raid_chance(target: str, crew: tuple[str, ...]) -> float:
    if GOLD in crew:
        return 0.9
    strength = sum(TRINKETS[code].points for code in crew)
    return win_chance(strength, TRINKETS[target].points, maximum=0.8)


def require_copies(stock: dict[str, int], copies: tuple[str, ...]) -> None:
    if any(stock.get(code, 0) < amount for code, amount in Counter(copies).items()):
        raise GameError("Выбранных грязнулек уже нет в коллекции в нужном количестве.")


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

    async def raid(
        self, chat_id: int, attacker: Player, victim_id: int, target: str, crew: tuple[str, ...]
    ) -> Theft:
        if attacker.user_id == victim_id or not 1 <= len(crew) <= RAID_LIMIT:
            raise GameError("На кражу у другого игрока нужно отправить от одной до трёх грязнулек.")
        async with self.database.write(chat_id) as chat:
            await chat.close_season_if_due(int(time()))
            require_copies(await chat.inventory(attacker.user_id), crew)
            require_copies(await chat.inventory(victim_id), (target,))
            chance = raid_chance(target, crew)
            stolen = self.rng.random() < chance
            losses = ()
            if not stolen or self.rng.random() < 0.35:
                losses = tuple(self.rng.sample(crew, self.rng.randint(1, len(crew))))
            await chat.register(attacker)
            for code in losses:
                await chat.change(attacker.user_id, code, -1)
            if stolen:
                await chat.change(victim_id, target, -1)
                await chat.change(attacker.user_id, target, 1)
            return Theft(stolen, losses, chance)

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
