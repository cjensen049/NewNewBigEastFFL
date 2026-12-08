"""Final-week playoff scenarios: every seed each team can still get, and what it takes.

NNBE rule: seeds 1-4 are the best records (points break ties), seeds 5-6 are the
most points among everyone else.

With one week left there are at most 6 undecided games, so all 64 winner
combinations are simply enumerated. Points can't be enumerated, so each scenario
assumes the current points order holds, and "swings" say how big a points margin
would change it (one pair of teams at a time).

Scores for the final week, and how much of each NFL game is left, come live from
Sleeper.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import httpx
import numpy as np

from fantasy_analyzer.analysis.weekly_digest import last_completed_week
from fantasy_analyzer.scraping.sleeper_projections import DEFAULT_SCORING, fetch_week_projections

_BY_RECORD = 4
_SPOTS = 6
_N_SIMS = 20_000
_MATCHUPS_URL = "https://api.sleeper.app/v1/league/{league_id}/matchups/{week}"
_SCORES_URL = "https://api.sleeper.app/scores/nfl/regular/{season}/{week}"


def is_spotlight_week(con: sqlite3.Connection) -> bool:
    """Whether to promote Playoff Scenarios (homepage banner, sidebar shading):
    from the week before the final one (when the page opens) until the final
    regular-season week is done."""
    row = con.execute(
        "SELECT league_id, playoff_week_start, last_scored_leg FROM leagues ORDER BY season DESC LIMIT 1"
    ).fetchone()
    if not row:
        return False
    league_id, pws, scored = row
    done = min(scored or 0, last_completed_week(con, league_id))
    return pws - 3 <= done < pws - 1


def seed_order(wins: list[float], pts: list[float]) -> list[int]:
    """Team indexes in seed order (seed 1 first), playoff teams only."""
    order = sorted(range(len(wins)), key=lambda i: (-wins[i], -pts[i]))
    wildcards = sorted(order[_BY_RECORD:], key=lambda i: -pts[i])
    return order[:_BY_RECORD] + wildcards[:_SPOTS - _BY_RECORD]


def _seed_of(team: int, wins: list[float], pts: list[float]) -> int:
    """A team's seed (1-6), or 0 if it misses the playoffs."""
    seeds = seed_order(wins, pts)
    return seeds.index(team) + 1 if team in seeds else 0


def _cover(hit: set[int], n: int, drop_order: list[int]) -> list[tuple[int, int]]:
    """Fewest-condition (mask, value) result combos that together cover exactly `hit`.

    Bit k of a combo is which side won open game k. Games early in `drop_order`
    are the first to be removed from a condition when they don't matter.
    """
    covered: set[int] = set()
    cubes = []
    for bits in sorted(hit):
        if bits in covered:
            continue
        mask, val = (1 << n) - 1, bits
        for k in drop_order:
            m, v = mask & ~(1 << k), val & ~(1 << k)
            if all(c in hit for c in range(1 << n) if c & m == v):
                mask, val = m, v
        covered.update(c for c in range(1 << n) if c & mask == val)
        cubes.append((mask, val))
    return sorted(cubes, key=lambda c: bin(c[0]).count("1"))


def _odds(teams: list[dict], games: list[tuple[int, int]], score_sd: float) -> np.ndarray:
    """Simulate the rest of the week. Returns [team][seed 1..6, out] probabilities."""
    n = len(teams)
    rng = np.random.default_rng(0)  # fixed seed: odds only move when the data does
    rem = np.array([t["remaining"] for t in teams])
    sd = np.array([
        score_sd * (min(t["remaining"] / t["projected_total"], 1.0) ** 0.5 if t["projected_total"] else 0.0)
        for t in teams
    ])
    week = np.array([t["week_points"] for t in teams]) + np.maximum(rng.normal(rem, sd, (_N_SIMS, n)), 0.0)
    wins = np.tile([float(t["wins"]) for t in teams], (_N_SIMS, 1))
    for a, b in games:
        a_won = week[:, a] >= week[:, b]
        wins[:, a] += a_won
        wins[:, b] += ~a_won
    pts = week + np.array([t["points_for"] for t in teams])

    rows = np.arange(_N_SIMS)[:, None]
    top = np.argsort(-(wins * 1e6 + pts), axis=1)[:, :_BY_RECORD]
    rest = pts.copy()
    rest[rows, top] = -np.inf
    wild = np.argsort(-rest, axis=1)[:, :_SPOTS - _BY_RECORD]
    seeds = np.hstack([top, wild])  # (sims, 6): team index holding each seed

    odds = np.array([np.bincount(seeds[:, s], minlength=n) for s in range(_SPOTS)]).T / _N_SIMS
    return np.hstack([odds, 1 - odds.sum(axis=1, keepdims=True)])


def build_scenarios(
    teams: list[dict], games: list[tuple[int, int]], ceiling: float, score_sd: float,
) -> list[dict]:
    """Seed odds, status, and per-seed / points-swing conditions for every team.

    teams: {owner, wins, points_for (both BEFORE this week), week_points (so far),
    remaining (projected points still to come), projected_total, playing (bool:
    any starter's NFL game unfinished)}. games: this week's (team, team) pairs.
    ceiling: largest points margin treated as possible.

    Returns the teams ordered by projected seed.
    """
    n = len(teams)
    wins0 = [t["wins"] for t in teams]
    banked = [t["points_for"] + t["week_points"] for t in teams]
    playing = [t["playing"] for t in teams]
    open_games = [g for g in games if playing[g[0]] or playing[g[1]]]
    decided = [g for g in games if g not in open_games]
    n_open = len(open_games)
    names = [t["owner"] for t in teams]

    def wins_for(bits: int) -> list[float]:
        wins = list(wins0)
        for a, b in decided:
            wins[a if teams[a]["week_points"] >= teams[b]["week_points"] else b] += 1
        for k, game in enumerate(open_games):
            wins[game[(bits >> k) & 1]] += 1
        return wins

    all_wins = [wins_for(bits) for bits in range(1 << n_open)]

    # Most likely finish: everyone scores their projection the rest of the way
    proj_week = [t["week_points"] + t["remaining"] for t in teams]
    proj_wins = list(wins0)
    for a, b in games:
        proj_wins[a if proj_week[a] >= proj_week[b] else b] += 1
    projected = seed_order(proj_wins, [t["points_for"] + p for t, p in zip(teams, proj_week)])
    odds = _odds(teams, games, score_sd)

    out = []
    for me in range(n):
        order = sorted(range(n_open), key=lambda k: me not in open_games[k])  # my game listed first
        drop_order = order[::-1]

        def ways(hit: set[int]) -> list[str]:
            texts = []
            for mask, val in _cover(hit, n_open, drop_order):
                legs = [
                    f"{names[open_games[k][(val >> k) & 1]]} beats {names[open_games[k][1 - ((val >> k) & 1)]]}"
                    for k in order if (mask >> k) & 1
                ]
                texts.append(" and ".join(legs) or "Any results")
            return texts

        by_seed: dict[int, set[int]] = {}
        swings: dict[tuple[int, int, int, int], set[int]] = {}
        in_worst, in_best = [], []
        for bits, wins in enumerate(all_wins):
            base = _seed_of(me, wins, banked)
            by_seed.setdefault(base, set()).add(bits)

            # Certainty bounds: everyone else explodes / only this team explodes
            worst = [p + (ceiling if i != me and playing[i] else 0) for i, p in enumerate(banked)]
            best = [p + (ceiling if i == me and playing[i] else 0) for i, p in enumerate(banked)]
            in_worst.append(_seed_of(me, wins, worst) > 0)
            in_best.append(_seed_of(me, wins, best) > 0)

            gains: dict[int, tuple[float, int]] = {}  # new seed -> smallest margin that gets `me` there
            for rival in range(n):
                if rival == me:
                    continue
                gainer, passed = (me, rival) if banked[rival] > banked[me] else (rival, me)
                gap = banked[passed] - banked[gainer]
                if not playing[gainer] or gap > ceiling:
                    continue
                # If they play each other, the loser can't also be the one who outscores by the margin
                match = next((k for k, g in enumerate(open_games) if {gainer, passed} == set(g)), None)
                if (match is not None and open_games[match][(bits >> match) & 1] != gainer
                        and teams[passed]["points_for"] >= teams[gainer]["points_for"]):
                    continue
                pts = list(banked)
                pts[gainer] = banked[passed] + 0.005
                new = _seed_of(me, wins, pts)
                if new == base:
                    continue
                if gainer == me:
                    if new not in gains or gap < gains[new][0]:
                        gains[new] = (gap, rival)
                else:
                    swings.setdefault((rival, me, base, new), set()).add(bits)
            for new, (_, rival) in gains.items():
                swings.setdefault((me, rival, base, new), set()).add(bits)

        swing_rows = [
            {
                "gainer": names[g], "passed": names[p], "margin": round(abs(banked[p] - banked[g]), 2),
                "from_seed": base, "to_seed": new, "ways": ways(hit),
            }
            for (g, p, base, new), hit in swings.items()
        ]
        swing_rows.sort(key=lambda s: (s["margin"], s["from_seed"] or 99))

        if all(in_worst):
            status = "Clinched"
        elif not any(in_best):
            status = "Eliminated"
        elif 0 not in by_seed:
            status = "In on points"
        else:
            status = "Alive"

        t = teams[me]
        opp = next((a if b == me else b for a, b in games if me in (a, b)), None)
        # Record shown is before this week, until every game is over
        won = n_open == 0 and opp is not None and all_wins[0][me] > t["wins"]
        lost = n_open == 0 and opp is not None and not won
        out.append({
            "owner": t["owner"],
            "wins": t["wins"] + won,
            "losses": t.get("losses", 0) + lost,
            "points_for": round(banked[me], 2),
            "opponent": None if opp is None else names[opp],
            "week_points": round(t["week_points"], 2),
            "week_projected": round(t["week_points"] + t["remaining"], 2),
            "status": status,
            "projected_seed": projected.index(me) + 1 if me in projected else 0,
            "odds": [round(float(p), 4) for p in odds[me]],
            "seeds": [{"seed": s, "ways": ways(by_seed[s])} for s in sorted(by_seed, key=lambda s: s or 99)],
            "swings": [] if status == "Eliminated" else swing_rows,
        })
    out.sort(key=lambda r: (r["projected_seed"] or 99, r["odds"][-1], -r["points_for"]))
    return out


def game_fraction_left(game: dict) -> float:
    """Fraction of an NFL game still to be played, from a Sleeper scores record."""
    if game.get("status") == "complete":
        return 0.0
    if game.get("status") == "pre_game":
        return 1.0
    meta = game.get("metadata") or {}
    minutes, _, secs = str(meta.get("time_remaining") or "0:00").partition(":")
    seconds = (4 - int(meta.get("quarter_num") or 1)) * 900 + int(minutes or 0) * 60 + int(secs or 0)
    return min(max(seconds / 3600, 0.02), 1.0)  # never 0 while live (overtime)


def fetch_live_week(league_id: str, season: int, week: int) -> tuple[list[dict], dict[str, float]]:
    """(Sleeper matchup rows, {nfl_team: fraction of its game still to be played}).

    Teams missing from the second dict aren't playing this week.
    Raises httpx.HTTPError if Sleeper is unreachable.
    """
    # verify=False: public read-only API (Windows SSL cert issue), same as sleeper.py
    with httpx.Client(transport=httpx.HTTPTransport(retries=3, verify=False), timeout=10.0) as client:
        matchups = client.get(_MATCHUPS_URL.format(league_id=league_id, week=week))
        matchups.raise_for_status()
        # Not ESPN: it answers 403 to our hosting provider
        scores = client.get(_SCORES_URL.format(season=season, week=week))
        scores.raise_for_status()

    left: dict[str, float] = {}
    for game in scores.json() or []:
        meta = game.get("metadata") or {}
        for team in (meta.get("home_team"), meta.get("away_team")):
            if team:
                left[team] = game_fraction_left(game)
    return matchups.json() or [], left


def _lineup(matchup: dict, game_left: dict, nfl_team: dict, proj: dict, average: float) -> dict:
    """One roster's live state: points so far, projected points to come, and
    whether any starter's NFL game is unfinished."""
    starters = matchup.get("starters") or []
    left = [game_left.get(nfl_team.get(p), 0.0) for p in starters]
    total = sum(proj.get(p, 0.0) for p in starters)
    remaining = sum(proj.get(p, 0.0) * f for p, f in zip(starters, left))
    if not total and left:  # no projections to be had: use the season average
        total = average
        remaining = total * float(np.mean(left))
    return {
        "week_points": float(matchup.get("points") or 0.0),
        "remaining": remaining,
        "projected_total": total,
        "playing": any(left),
    }


def _week_projections(con: sqlite3.Connection, season: int, week: int) -> dict[str, float]:
    """{player_id: projected points}, from the database, or straight from Sleeper
    if the weekly job hasn't saved this week yet."""
    stored = dict(con.execute(
        "SELECT player_id, projected_pts FROM player_projections WHERE season=? AND week=?", (season, week)
    ))
    return stored or {
        p["player_id"]: p["projected_pts"] for p in fetch_week_projections(season, week, DEFAULT_SCORING)
    }


def _pairs(matchups: list[dict]) -> list[list[dict]]:
    """Sleeper's flat matchup list grouped into head-to-head pairs."""
    grouped: dict[int, list[dict]] = {}
    for m in matchups:
        if m.get("matchup_id") is not None:
            grouped.setdefault(m["matchup_id"], []).append(m)
    return [g for g in grouped.values() if len(g) == 2]


def _add_result(record: dict, pts: float, opp_pts: float) -> None:
    """Add one finished (or assumed) game to a team's record."""
    record["wins"] += 1 if pts > opp_pts else 0.5 if pts == opp_pts else 0
    record["losses"] += 1 if pts < opp_pts else 0.5 if pts == opp_pts else 0
    record["points_for"] += pts
    record["scores"].append(pts)


def get_playoff_scenarios(con: sqlite3.Connection, league_id: str, season: int, pws: int) -> dict:
    """Scenarios for the final regular-season week, using live scores.

    If the week before it isn't final in the database yet, that week is read
    live too: unfinished (or not yet started) games are assumed to end on
    projection, and are listed in `assumed`. Not ready (with a message) until the
    week before THAT one is final in the database.
    """
    week = pws - 1
    not_ready = {
        "season": season, "week": week, "ready": False, "teams": [],
        "message": f"Playoff scenarios open once week {week - 2} is final (updated Tuesday).",
    }
    scored = con.execute("SELECT last_scored_leg FROM leagues WHERE league_id=?", (league_id,)).fetchone()
    in_db = min(scored[0] or 0, last_completed_week(con, league_id), week - 1)
    if in_db < week - 2:
        return not_ready

    owners = {
        r[0]: r[1] for r in con.execute(
            "SELECT lo.roster_id, o.canonical_name FROM league_owners lo "
            "JOIN owners o ON o.user_id = lo.user_id WHERE lo.league_id=?",
            (league_id,),
        )
    }
    record = {rid: {"wins": 0.0, "losses": 0.0, "points_for": 0.0, "scores": []} for rid in owners}
    for rid, pts, opp_pts in con.execute(
        """SELECT m1.roster_id, m1.points, m2.points FROM matchups m1
           JOIN matchups m2 ON m2.league_id = m1.league_id AND m2.week = m1.week
            AND m2.matchup_id = m1.matchup_id AND m2.roster_id != m1.roster_id
           WHERE m1.league_id=? AND m1.week<=?""",
        (league_id, in_db),
    ):
        _add_result(record[rid], pts, opp_pts)
    average = {rid: float(np.mean(r["scores"] or [120.0])) for rid, r in record.items()}
    nfl_team = dict(con.execute("SELECT player_id, team FROM players"))

    assumed = []
    if in_db < week - 1:
        matchups, game_left = fetch_live_week(league_id, season, week - 1)
        proj = _week_projections(con, season, week - 1)
        for pair in _pairs(matchups):
            sides = [
                (m["roster_id"], _lineup(m, game_left, nfl_team, proj, average[m["roster_id"]]))
                for m in pair
            ]
            finals = [s["week_points"] + s["remaining"] for _, s in sides]
            for i, (rid, _) in enumerate(sides):
                _add_result(record[rid], finals[i], finals[1 - i])
            if any(s["playing"] for _, s in sides):
                w = 0 if finals[0] >= finals[1] else 1
                (win_id, win), (lose_id, lose) = sides[w], sides[1 - w]
                text = f"{owners[win_id]} beats {owners[lose_id]}, {finals[w]:.1f} to {finals[1 - w]:.1f}"
                if win["week_points"] or lose["week_points"]:
                    text += f" (now {win['week_points']:.2f} to {lose['week_points']:.2f})"
                assumed.append(text)

    matchups, game_left = fetch_live_week(league_id, season, week)
    proj = _week_projections(con, season, week)
    teams, games = [], []
    for pair in _pairs(matchups):
        games.append((len(teams), len(teams) + 1))
        for m in pair:
            rid = m["roster_id"]
            r = record[rid]
            teams.append({
                "owner": owners[rid], "wins": r["wins"], "losses": r["losses"], "points_for": r["points_for"],
                **_lineup(m, game_left, nfl_team, proj, average[rid]),
            })

    # A points margin bigger than the league's best week ever is treated as impossible
    ceiling = con.execute("SELECT MAX(points) FROM matchups").fetchone()[0] or 250.0
    score_sd = float(np.mean([np.std(r["scores"]) for r in record.values() if r["scores"]] or [25.0]))

    return {
        "season": season, "week": week, "ready": True,
        "assumed": assumed,  # unfinished games from the week before, if any
        "final": not any(t["playing"] for t in teams),
        "started": any(t["week_points"] > 0 for t in teams),
        "updated": datetime.now(timezone.utc).isoformat(),
        "teams": build_scenarios(teams, games, float(ceiling), score_sd),
    }
