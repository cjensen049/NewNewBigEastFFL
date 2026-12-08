"""Tests for final-week playoff scenarios."""

from fantasy_analyzer.analysis.playoff_scenarios import build_scenarios, seed_order


def _team(owner: str, wins: int, pf: float, playing: bool = True, week: float = 0.0) -> dict:
    return {
        "owner": owner, "wins": wins, "losses": 13 - wins, "points_for": pf, "week_points": week,
        "remaining": 100.0 if playing else 0.0, "projected_total": 100.0, "playing": playing,
    }


def _league(**kwargs) -> tuple[list[dict], list[tuple[int, int]]]:
    # A runs away; D and E fight for the last record spot; H has points but no wins
    wins = [11, 9, 9, 7, 7, 5, 4, 2]
    pf = [1900, 1700, 1650, 1500, 1520, 1510, 1000, 1600]
    teams = [_team(n, w, p, **kwargs) for n, w, p in zip("ABCDEFGH", wins, pf)]
    return teams, [(0, 6), (1, 5), (2, 7), (3, 4)]


def test_seed_order_top4_by_record_then_points():
    teams, _ = _league()
    order = seed_order([t["wins"] for t in teams], [t["points_for"] for t in teams])
    # E beats D on the points tiebreak; H and F are the points wildcards
    assert [teams[i]["owner"] for i in order] == ["A", "B", "C", "E", "H", "F"]


def test_statuses_ways_and_swings():
    teams, games = _league()
    rows = {r["owner"]: r for r in build_scenarios(teams, games, ceiling=250.0, score_sd=25.0)}

    assert rows["A"]["status"] == "Clinched"
    assert rows["G"]["status"] == "Eliminated"
    assert rows["D"]["status"] == "Alive"
    # D gets seed 4 exactly by winning its own game; losing leaves it out on points
    assert {s["seed"]: s["ways"] for s in rows["D"]["seeds"]} == {4: ["D beats E"], 0: ["E beats D"]}
    # Losing, D needs to pass F (the last wildcard): 10 points, not H's 100
    swing = next(s for s in rows["D"]["swings"] if s["from_seed"] == 0)
    assert (swing["gainer"], swing["passed"], swing["margin"], swing["to_seed"]) == ("D", "F", 10.0, 6)
    assert swing["ways"] == ["E beats D"]
    for r in rows.values():
        assert abs(sum(r["odds"]) - 1) < 0.01


def test_finished_week_is_settled():
    teams, games = _league(playing=False, week=100.0)
    teams[3]["week_points"] = 130.0  # D beats E
    rows = build_scenarios(teams, games, ceiling=250.0, score_sd=25.0)

    assert [r["owner"] for r in rows[:6]] == ["A", "B", "C", "D", "H", "E"]
    assert all(r["status"] in ("Clinched", "Eliminated") and not r["swings"] for r in rows)
    assert all(len(r["seeds"]) == 1 for r in rows)
    assert next(r for r in rows if r["owner"] == "D")["wins"] == 8
    assert all(max(r["odds"]) == 1 for r in rows)
