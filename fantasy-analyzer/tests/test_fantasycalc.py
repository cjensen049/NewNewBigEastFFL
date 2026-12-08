"""Tests for FantasyCalc draft pick parsing."""

from fantasy_analyzer.scraping.fantasycalc import pick_values


def _pick(name: str, value: float) -> dict:
    return {"player": {"name": name, "position": "PICK"}, "value": value}


def test_pick_values_handles_tiered_untiered_and_slot_names():
    items = [
        _pick("2027 1st (Early)", 5000), _pick("2027 1st (Late)", 2600), _pick("2027 1st", 2900),
        _pick("2028 2nd", 1500), _pick("2027 Pick 3.01", 900),
        {"player": {"name": "Some Player", "position": "WR"}, "value": 100},
    ]
    assert pick_values(items) == {
        (2027, 1, "early"): 5000,
        (2027, 1, "late"): 2600,   # the untiered 2027 1st is dropped
        (2028, 2, "mid"): 1500,    # untiered is all there is
        (2027, 3, "early"): 900,
    }
