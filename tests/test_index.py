"""The index formula against the anchors promised in the methodology."""

from datetime import datetime
from itertools import count

import pytest

from golden_radar import kb
from golden_radar.index import Item, category_multiplier, compute, indicator_item, status_of

BASE = kb.load()
W = {c: share * 5 for c, share in BASE.index["category_shares"].items()}


_keys = count(1)


def item(value, multiplier=1.0, driver=None, kind="event"):
    """An item of its own factor unless `driver` is given."""
    return Item(kind=kind, key=next(_keys), title="", driver=driver, value=value, multiplier=multiplier, half_life=7)


def quiet_day():
    return [item(1) for _ in range(5)] + [item(-1) for _ in range(5)]


def decayed(impact, days, half_life):
    return impact * 2 ** (-days / half_life)


def index(items):
    return compute(items, BASE).value


def test_quiet_day_is_zero():
    assert index(quiet_day()) == pytest.approx(0.0, abs=0.01)


@pytest.mark.parametrize("days, expected", [(0, -4.31), (14, -3.09), (45, -1.10), (90, -0.11)])
def test_political_crisis_fades_over_months(days, expected):
    assert index(quiet_day() + [item(decayed(-5, days, 45), W["pol"])]) == pytest.approx(expected, abs=0.02)


def test_one_technical_failure_does_not_look_like_a_crisis():
    assert index(quiet_day() + [item(-3, W["tech"])]) == pytest.approx(-1.44, abs=0.02)


def test_a_stream_of_minor_news_never_adds_up_to_a_crisis():
    stream = [item(decayed(-1, k, 14)) for k in range(400) if abs(decayed(-1, k, 14)) >= BASE.index["cutoff"]]
    assert -1.0 < index(stream) < 0
    assert index(stream) == pytest.approx(-0.25, abs=0.03)


def test_gold_indicator_moves_the_index():
    assert index(quiet_day() + [item(4, 1.0, driver="gold_price", kind="indicator")]) == pytest.approx(2.88, abs=0.02)


def test_contributions_add_up_to_the_index():
    result = compute(quiet_day() + [item(-5, W["pol"]), item(3, W["eco"])], BASE)
    assert sum(i.contribution for i in result.items) == pytest.approx(result.value)


def test_indicator_and_news_of_one_factor_are_not_counted_twice():
    news = item(3, W["eco"], driver="gold_price")
    indicator = item(4, 1.0, driver="gold_price", kind="indicator")
    result = compute([news, indicator], BASE)
    assert news.weight == 0 and indicator.weight > 0
    assert result.value == pytest.approx(compute([item(4, 1.0, driver="gold_price", kind="indicator")], BASE).value)


def test_repeats_within_one_factor_weigh_less():
    first, second = item(-3, 1.0, driver="power_supply"), item(-3, 1.0, driver="power_supply")
    compute([first, second], BASE)
    assert {round(first.rank_factor, 2), round(second.rank_factor, 2)} == {1.0, BASE.index["within_driver_decay"]}


def test_category_weights_are_not_equal_and_sum_to_one():
    shares = BASE.index["category_shares"]
    assert sum(shares.values()) == pytest.approx(1.0) and len(set(shares.values())) == 5
    assert category_multiplier({"pol": 3, "eco": 0, "soc": 0, "tech": 0, "nat": 0}, BASE) == pytest.approx(1.25)


def test_status_bands():
    assert status_of(-4.0, BASE)["key"] == "critical" and status_of(0.2, BASE)["key"] == "neutral"
    assert status_of(5.0, BASE)["key"] == "very_good"


def test_one_minor_event_does_not_change_the_status():
    assert status_of(index([item(-2, W["pol"] * 0.7)]), BASE)["key"] == "neutral"
    assert status_of(index([item(-3, W["pol"] * 0.7)]), BASE)["key"] == "attention"


def test_a_critical_event_in_force_is_never_a_neutral_day():
    result = compute([item(-5, W["pol"]), item(5, W["pol"])], BASE)
    assert result.value == pytest.approx(0.0, abs=0.01)
    assert status_of(result.value, BASE, result.items)["key"] == "attention"


def test_a_market_indicator_is_never_scored_like_a_stoppage():
    row = {"indicator": "gold", "score": -4.82, "day": "2026-11-20", "value": 3900.0, "detail": ""}
    limit = BASE.index["indicators"]["gold"]["max_score"]
    assert indicator_item(row, datetime(2026, 11, 20, 12), BASE).value == -limit


def test_news_of_one_situation_count_once():
    def story(value, situation):
        event = item(value, driver="power_supply")
        event.situation = situation
        return event

    one_story = compute([story(-2.0, 1), story(-1.8, 1), story(-1.5, 1)], BASE)
    assert [i.rank_factor for i in one_story.items] == [1.0, 0.0, 0.0]
    assert one_story.value == pytest.approx(index([item(-2.0)]), abs=0.001)
    two_stories = compute([story(-2.0, 1), story(-1.8, 2)], BASE)
    assert two_stories.value < one_story.value                      # another situation of the same factor adds, less than in full
    relief = compute([story(-2.0, 1), story(1.0, 1)], BASE)
    assert relief.value > one_story.value                           # good news inside the situation is counted too
