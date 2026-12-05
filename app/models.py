from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Player:
    user_id: int
    display_name: str
    username: str | None
    loot: int


@dataclass(frozen=True, slots=True)
class ChatSettings:
    chat_id: int
    daily_enabled: bool
    daily_time: str
