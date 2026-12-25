from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class Player:
    user_id: int
    display_name: str
    username: str | None = None


@dataclass(frozen=True, slots=True)
class Rank:
    name: str
    countries: int
    copies: int


@dataclass(frozen=True, slots=True)
class Theft:
    stolen: bool
    losses: tuple[str, ...]
    chance: float
    captured: tuple[str, ...]
    attempts: int
    became_aggressor: bool


class Modifier(StrEnum):
    AGGRESSOR = "Агрессор"
    LUDIK = "Лудик"


@dataclass(slots=True)
class Progress:
    attempts: int = 5
    refill_at: int = 0
    theft_streak: int = 0
    last_theft: int = 0
    aggressor_until: int = 0
    casino_streak: int = 0
    casino_ready_at: int = 0
    ludik_until: int = 0

    def modifiers(self, now: int) -> tuple[Modifier, ...]:
        return tuple(
            modifier for modifier, until in (
                (Modifier.AGGRESSOR, self.aggressor_until),
                (Modifier.LUDIK, self.ludik_until),
            ) if until > now
        )


@dataclass(frozen=True, slots=True)
class Attempts:
    remaining: int
    wait: int


@dataclass(slots=True)
class DailyGame:
    raids: int
    bank: list[str] | None


class CasinoOutcome(StrEnum):
    WIN = "win"
    NOTHING = "nothing"
    LOSE_ONE = "lose_one"
    LOSE_ALL = "lose_all"


@dataclass(frozen=True, slots=True)
class CasinoResult:
    outcome: CasinoOutcome
    won: tuple[str, ...]
    lost: tuple[str, ...]
    bank_remaining: int
    ludik_bonus: tuple[str, ...]
    ludik_losses: tuple[str, ...]
    became_ludik: bool


@dataclass(frozen=True, slots=True)
class Duel:
    winner_id: int
    challenger_fighter: str
    opponent_fighter: str
    transferred_stake: str
    challenger_chance: float


@dataclass(frozen=True, slots=True)
class Season:
    chat_id: int
    ends_at: int
    ranks: tuple[Rank, ...]
