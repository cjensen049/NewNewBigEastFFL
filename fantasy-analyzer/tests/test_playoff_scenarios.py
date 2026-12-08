"""Tests for final-week playoff scenarios."""

import sqlite3

from fantasy_analyzer.analysis import playoff_scenarios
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


def test_unfinished_previous_week_is_read_live_and_listed(monkeypatch):
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE leagues (league_id TEXT, last_scored_leg INT);
        CREATE TABLE owners (user_id TEXT, canonical_name TEXT);
        CREATE TABLE league_owners (league_id TEXT, user_id TEXT, roster_id INT);
        CREATE TABLE matchups (league_id TEXT, week INT, matchup_id INT, roster_id INT, points REAL, is_playoff INT);
        CREATE TABLE players (player_id TEXT, team TEXT);
        CREATE TABLE player_projections (season INT, week INT, player_id TEXT, projected_pts REAL);
        INSERT INTO leagues VALUES ('L', 1);
        INSERT INTO matchups VALUES ('L', 1, 1, 1, 100, 0), ('L', 1, 1, 2, 90, 0);
        INSERT INTO players VALUES ('p1', 'DAL'), ('p2', 'SEA');
        INSERT INTO player_projections VALUES (2026, 2, 'p1', 20), (2026, 2, 'p2', 10),
                                              (2026, 3, 'p1', 20), (2026, 3, 'p2', 10);
    """)

    for i, name in enumerate("ABCDEFGH", 1):  # at least as many teams as playoff spots
        con.execute("INSERT INTO owners VALUES (?, ?)", (name, name))
        con.execute("INSERT INTO league_owners VALUES ('L', ?, ?)", (name, i))

    def live(league_id, season, week):
        in_progress = week == 2
        points = (50, 70, 80, 81, 82, 83, 84, 85) if in_progress else (0,) * 8
        rows = [
            {"roster_id": i, "matchup_id": (i + 1) // 2, "points": points[i - 1], "starters": [f"p{i}"]}
            for i in range(1, 9)
        ]
        return rows, {"DAL": 0.5 if in_progress else 1.0, "SEA": 0.0 if in_progress else 1.0}

    monkeypatch.setattr(playoff_scenarios, "fetch_live_week", live)
    result = playoff_scenarios.get_playoff_scenarios(con, "L", 2026, pws=4)

    # A has half a game left: 50 + 10 projected, still short of B's 70
    assert result["assumed"] == ["B beats A, 70.0 to 60.0 (now 70.00 to 50.00)"]
    teams = {t["owner"]: t for t in result["teams"]}
    assert (teams["A"]["wins"], teams["A"]["points_for"]) == (1.0, 160.0)
    assert (teams["B"]["wins"], teams["B"]["points_for"]) == (1.0, 160.0)

    # Before that week kicks off, the page is already open on projections alone
    monkeypatch.setattr(playoff_scenarios, "fetch_live_week", lambda *args: (
        [{**m, "points": 0} for m in live(*args)[0]], {"DAL": 1.0, "SEA": 1.0},
    ))
    result = playoff_scenarios.get_playoff_scenarios(con, "L", 2026, pws=4)
    assert result["ready"] and "A beats B, 20.0 to 10.0" in result["assumed"]


def test_game_fraction_left():
    live = {"status": "in_game", "metadata": {"quarter_num": 2, "time_remaining": "07:30"}}
    assert playoff_scenarios.game_fraction_left(live) == 0.625
    assert playoff_scenarios.game_fraction_left({"status": "complete"}) == 0.0
    assert playoff_scenarios.game_fraction_left({"status": "pre_game"}) == 1.0
    overtime = {"status": "in_game", "metadata": {"quarter_num": 5, "time_remaining": "04:00"}}
    assert playoff_scenarios.game_fraction_left(overtime) == 0.02


def test_spotlight_runs_from_week_13_to_the_end_of_week_14():
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE leagues (league_id TEXT, season INT, playoff_week_start INT, last_scored_leg INT);
        CREATE TABLE matchups (league_id TEXT, week INT, points REAL, is_playoff INT);
        INSERT INTO leagues VALUES ('L', 2027, 15, 0);
    """)
    shown = []
    for week in range(1, 15):
        con.execute("INSERT INTO matchups VALUES ('L', ?, 100, 0)", (week,))
        con.execute("UPDATE leagues SET last_scored_leg = ?", (week,))
        if playoff_scenarios.is_spotlight_week(con):
            shown.append(week)
    assert shown == [12, 13]  # last completed week
