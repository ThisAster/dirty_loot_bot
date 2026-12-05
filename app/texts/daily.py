import random

from app.models import Player


PLACES = (
    "Китай-город — там сегодня респawn жирный",
    "Ионотека. Там тихо, но грязнульки сами идут в руки",
    "туда, где много грязнулек: район пока засекречен",
    "на вольный лут — город сам подскажет маршрут",
    "в легендарный спот у метро. Не палим его в общем чате",
)

OPENERS = (
    "Так, что тут у нас…",
    "Сводка с полей грязнульки:",
    "Доброе лутерское. Проверяем обстановку:",
    "Внимание, бригада. Утренний расклад:",
)


def _plural(amount: int) -> str:
    last_two = amount % 100
    if 11 <= last_two <= 14:
        return "грязнулек"
    return {1: "грязнульку", 2: "грязнульки", 3: "грязнульки", 4: "грязнульки"}.get(amount % 10, "грязнулек")


def daily_report(total: int, leader: Player | None) -> str:
    """Build a fresh in-character daily message without external AI/API costs."""
    place = random.choice(PLACES)
    opener = random.choice(OPENERS)
    if leader is None:
        score = "Пока лут пустой — кто первым заберёт грязнульку, тот и лега."
    else:
        score = (
            f"Сегодня уже залутано {total} {_plural(total)}. "
            f"Лега пока — {leader.display_name}: {leader.loot} {_plural(leader.loot)}."
        )
    return f"{opener}\n\nСегодня го на {place}.\n\n{score}\n\n/loot — залутать себе, /top — глянуть иерархию."


def loot_reply(name: str, amount: int, total: int) -> str:
    lines = (
        f"{name} залутал {amount} {_plural(amount)}. Теперь в кармане {total}.",
        f"Есть контакт: {name} +{amount} {_plural(amount)}. Всего — {total}.",
        f"Лут подтверждён. {name} забирает {amount} {_plural(amount)} и выходит на {total}.",
    )
    return random.choice(lines)


def plural(amount: int) -> str:
    return _plural(amount)
