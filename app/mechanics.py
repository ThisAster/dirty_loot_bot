from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.catalog import COUNTRIES
from app.models import Progress

THEFT_CAPACITY = 5
THEFT_REFILL = 30 * 60
THEFT_CREW_LIMIT = 3
AGGRESSOR_DECAY = 90 * 60
CASINO_COOLDOWN = 60 * 60
CASINO_BANK_SIZE = 30
CASINO_MIN_STAKE = 2
CASINO_MAX_STAKE = 4
CASINO_COLORS = ("🔴", "🔵", "🟣", "🟢")
RAID_DAILY_LIMIT = 2
RAID_LOBBY_SECONDS = 2 * 60
REMOVAL_POINTS = (3 * sum(entry.points for entry in COUNTRIES.values()) + len(COUNTRIES) - 1) // len(COUNTRIES)
MOSCOW = ZoneInfo("Europe/Moscow")


@dataclass(frozen=True, slots=True)
class RaidLocation:
    name: str
    cost: int
    weight_power: int


RAID_LOCATIONS = {
    "china": RaidLocation("Китай-город", 4, 6),
    "ion": RaidLocation("Ионотека", 3, 3),
    "club": RaidLocation("Гей-клуб", 1, 0),
}


def game_day(now: int) -> tuple[str, int]:
    date = datetime.fromtimestamp(now, MOSCOW).date()
    midnight = datetime.combine(date + timedelta(days=1), time.min, MOSCOW)
    return date.isoformat(), int(midnight.timestamp())


def refill_attempts(progress: Progress, now: int) -> None:
    if progress.refill_at and now >= progress.refill_at:
        recovered = 1 + (now - progress.refill_at) // THEFT_REFILL
        progress.attempts = min(THEFT_CAPACITY, progress.attempts + recovered)
        progress.refill_at += recovered * THEFT_REFILL
        if progress.attempts == THEFT_CAPACITY:
            progress.refill_at = 0
