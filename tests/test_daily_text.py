from app.models import Player
from app.texts.daily import daily_report, plural


def test_plural_forms() -> None:
    assert plural(1) == "грязнульку"
    assert plural(2) == "грязнульки"
    assert plural(5) == "грязнулек"
    assert plural(11) == "грязнулек"
    assert plural(21) == "грязнульку"


def test_report_has_score_and_leader() -> None:
    leader = Player(1, "Лега", None, 7)
    report = daily_report(13, leader)
    assert "13" in report
    assert "Лега" in report
    assert "/loot" in report
