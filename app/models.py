from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Player:
    user_id: int
    display_name: str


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
