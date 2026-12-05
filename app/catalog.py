import csv
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Trinket:
    code: str
    name: str
    points: int


with Path(__file__).with_name("countries.csv").open(encoding="utf-8", newline="") as source:
    COUNTRIES = {
        row["code"]: Trinket(row["code"], row["name"], int(row["points"]))
        for row in csv.DictReader(source)
    }

GOLD = "GLD"
TRINKETS = {**COUNTRIES, GOLD: Trinket(GOLD, "Золотая грязнулька", 0)}
