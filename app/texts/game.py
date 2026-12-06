from collections import Counter
from collections.abc import Iterable, Mapping
from html import escape

from app.catalog import TRINKETS
from app.models import Rank


def item(code: str, quantity: int = 1) -> str:
    trinket = TRINKETS[code]
    return f"{trinket.name} ×{quantity} · {trinket.points} б."


def items(copies: Iterable[str] | Mapping[str, int]) -> str:
    counts = Counter(copies)
    entries = list(counts.items())
    text = ", ".join(item(code, count) for code, count in entries[:12])
    if len(entries) > 12:
        text += f" и ещё {len(entries) - 12} видов"
    return text


def wait_time(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes}:{seconds:02d}"


def ranking(ranks: tuple[Rank, ...], season: bool = False) -> str:
    title = "🏆 Итоги трёх суток" if season else "🏆 Топ коллекций"
    lines = [f"<b>{title}</b>"]
    if not ranks:
        return f"{lines[0]}\n\nПока никто не собрал ни одной страны."
    for index, rank in enumerate(ranks, 1):
        reward = " · 🥇 +1 золотая" if season and index <= 2 else ""
        lines.append(
            f"{index}. {escape(rank.name[:100])} · стран {rank.countries} · копий {rank.copies}{reward}"
        )
    return "\n".join(lines)
