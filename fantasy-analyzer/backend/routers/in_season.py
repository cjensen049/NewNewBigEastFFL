"""In-Season router — /api/in-season/* endpoints."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections import defaultdict

import httpx
from fastapi import APIRouter, Depends, HTTPException

from backend.routers.db import get_db
from fantasy_analyzer.analysis.history import (
    compute_luck_scores,
    get_all_seasons,
    get_all_time_luck,
    get_available_seasons,
    get_race_to_bottom,
    get_rtb_history,
    get_standings_snapshot,
)
from fantasy_analyzer.analysis.playoff_scenarios import get_playoff_scenarios, is_spotlight_week
from fantasy_analyzer.analysis.power_rankings import compute_power_rankings
from fantasy_analyzer.analysis.dynasty_rankings import (
    add_rank_movement,
    compute_dynasty_rankings,
    compute_dynasty_rankings_overall,
    get_available_dynasty_sources,
    get_dynasty_rankings_checkpoints,
    get_dynasty_rankings_snapshot,
)
from fantasy_analyzer.analysis.projection_performance import get_projection_performance
from fantasy_analyzer.analysis.weekly_digest import get_weekly_preview, get_weekly_recap

router = APIRouter()
log = logging.getLogger(__name__)


def _luck_verdict(diff: float) -> str:
    """Convert a luck diff value to a human-readable verdict."""
    if diff >= 1.5:   return "Very Lucky"
    if diff >= 0.5:   return "Lucky"
    if diff >= -0.5:  return "Average"
    if diff >= -1.5:  return "Unlucky"
    return "Very Unlucky"


@router.get("/seasons")
def luck_seasons(con: sqlite3.Connection = Depends(get_db)) -> dict:
    """List of available seasons for in-season tools."""
    seasons = sorted(get_available_seasons(con), reverse=True)
    return {"seasons": seasons}


@router.get("/snapshot/{season}")
def standings_snapshot(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Standings snapshot: luck scores + next opponent + remaining SoS for the home page."""
    row = con.execute(
        "SELECT league_id, playoff_week_start FROM leagues WHERE season = ?", (season,)
    ).fetchone()
    if not row:
        return {"season": season, "current_week": 0, "next_week": None, "rows": []}
    result = get_standings_snapshot(con, row[0], season, row[1])
    if not result:
        return {"season": season, "current_week": 0, "next_week": None, "rows": []}
    for r in result["rows"]:
        r["luck_verdict"] = _luck_verdict(r["luck_diff"])
    return result


def _attach_narratives(con: sqlite3.Connection, league_id: str, season: int, week: int, kind: str, matchups: list[dict]) -> None:
    """Mutate each matchup dict in place, adding a `narrative` field (None if not generated yet)."""
    texts = {
        r[0]: r[1] for r in con.execute(
            "SELECT matchup_id, text FROM weekly_narratives WHERE league_id=? AND season=? AND week=? AND kind=?",
            (league_id, season, week, kind),
        )
    }
    for m in matchups:
        m["narrative"] = texts.get(m["matchup_id"])


@router.get("/weekly-recap/{season}")
def weekly_recap(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Last completed week's results, closest game, blowout, and top performer."""
    row = con.execute("SELECT league_id FROM leagues WHERE season = ?", (season,)).fetchone()
    if not row:
        return {"season": season, "recap": None}
    recap = get_weekly_recap(con, row[0], season)
    if recap:
        _attach_narratives(con, row[0], season, recap["week"], "recap", recap["matchups"])
    return {"season": season, "recap": recap}


@router.get("/weekly-preview/{season}")
def weekly_preview(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Upcoming week's matchups with naive projected totals and bye-week flags."""
    row = con.execute(
        "SELECT league_id, playoff_week_start FROM leagues WHERE season = ?", (season,)
    ).fetchone()
    if not row:
        return {"season": season, "preview": None}
    league_id, pws = row
    preview = get_weekly_preview(con, league_id, season, pws)
    if preview:
        _attach_narratives(con, league_id, season, preview["week"], "preview", preview["matchups"])
    return {"season": season, "preview": preview}


@router.get("/luck/all-time")
def luck_all_time(con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Aggregated luck scores across all seasons per owner."""
    all_luck = get_all_time_luck(con)

    agg: dict[str, dict] = defaultdict(lambda: {
        "luck": 0.0, "seasons": 0,
        "aw": 0, "al": 0, "at": 0,
        "sw": 0, "sl": 0, "st": 0,
    })
    for r in all_luck:
        o = r["owner"]
        agg[o]["luck"] += r["luck_diff"]
        agg[o]["seasons"] += 1
        agg[o]["aw"] += r["actual_wins"]
        agg[o]["al"] += r["actual_losses"]
        agg[o]["at"] += r["actual_ties"]
        agg[o]["sw"] += r["sim_wins"]
        agg[o]["sl"] += r["sim_losses"]
        agg[o]["st"] += r["sim_ties"]

    out = []
    for owner, d in sorted(agg.items(), key=lambda x: -x[1]["luck"]):
        ag = d["aw"] + d["al"] + d["at"]
        sg = d["sw"] + d["sl"] + d["st"]
        actual_wp = (d["aw"] + 0.5 * d["at"]) / ag if ag else 0.0
        sim_wp = (d["sw"] + 0.5 * d["st"]) / sg if sg else 0.0
        out.append({
            "owner": owner,
            "actual_record": f"{d['aw']}-{d['al']}",
            "actual_win_pct": round(actual_wp, 4),
            "sim_record": f"{d['sw']}-{d['sl']}",
            "sim_win_pct": round(sim_wp, 4),
            "win_pct_diff": round(actual_wp - sim_wp, 4),
            "total_luck": round(d["luck"], 2),
            "verdict": _luck_verdict(d["luck"] / d["seasons"] if d["seasons"] else 0),
        })
    return {"rows": out}


@router.get("/luck/{season}")
def luck_by_season(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Luck-o-Meter scores for a single season."""
    row = con.execute(
        "SELECT league_id, playoff_week_start FROM leagues WHERE season = ?", (season,)
    ).fetchone()
    if not row:
        return {"season": season, "rows": []}

    luck_rows = compute_luck_scores(con, row[0], season, row[1])
    out = []
    for r in luck_rows:
        actual_win_pct = r["actual_win_pct"]
        sim_win_pct = r["sim_win_pct"]
        out.append({
            "owner": r["owner"],
            "actual_wins": r["actual_wins"],
            "actual_losses": r["actual_losses"],
            "actual_win_pct": round(actual_win_pct, 4),
            "sim_wins": r["sim_wins"],
            "sim_losses": r["sim_losses"],
            "sim_win_pct": round(sim_win_pct, 4),
            "win_pct_diff": round(actual_win_pct - sim_win_pct, 4),
            "luck_diff": round(r["luck_diff"], 2),
            "verdict": _luck_verdict(r["luck_diff"]),
        })
    return {"season": season, "rows": out}


@router.get("/dynasty-rankings/{season}")
def dynasty_rankings(
    season: int,
    source: str = "overall",
    checkpoint: str = "current",
    con: sqlite3.Connection = Depends(get_db),
) -> dict:
    """Dynasty power rankings: roster value + draft capital + age curve.

    `source` is one of the available valuation sources (e.g. "dynastyprocess",
    "fantasycalc") or "overall" to blend the composite across all of them.
    `checkpoint` is "current" (live, recomputed from today's data) or one of
    the frozen checkpoints returned by /dynasty-rankings-checkpoints/{season}.
    """
    available_sources = get_available_dynasty_sources(con)

    row = con.execute(
        "SELECT league_id FROM leagues WHERE season = ?", (season,)
    ).fetchone()
    if not row:
        return {
            "season": season, "data_date": None, "source": source, "checkpoint": checkpoint,
            "available_sources": available_sources, "available_checkpoints": [], "rows": [],
        }
    league_id = row[0]
    checkpoints = get_dynasty_rankings_checkpoints(con, league_id, season)

    if checkpoint != "current":
        result = get_dynasty_rankings_snapshot(con, league_id, season, checkpoint, source)
    elif source == "overall":
        result = compute_dynasty_rankings_overall(con, league_id, season)
    else:
        result = compute_dynasty_rankings(con, league_id, season, source)
    result = add_rank_movement(con, source, result)

    return {
        **result, "source": source, "checkpoint": checkpoint,
        "available_sources": available_sources, "available_checkpoints": checkpoints,
    }


@router.get("/projection-performance/{season}")
def projection_performance(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Each owner's starters' actual points vs. Sleeper projections, by week and for the season,
    plus lineup efficiency as a separate measure."""
    row = con.execute("SELECT league_id FROM leagues WHERE season = ?", (season,)).fetchone()
    if not row:
        return {"season": season, "weeks": [], "rows": []}
    return get_projection_performance(con, row[0], season)


@router.get("/power-rankings/{season}")
def power_rankings(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Power rankings for the current season with playoff odds via Monte Carlo."""
    row = con.execute(
        "SELECT league_id, playoff_week_start FROM leagues WHERE season = ?", (season,)
    ).fetchone()
    if not row:
        return {"season": season, "current_week": 0, "rows": []}
    return compute_power_rankings(con, row[0], season, row[1])


_scenario_cache: dict[int, tuple[float, dict]] = {}
_SCENARIO_TTL_SECONDS = 60


@router.get("/playoff-scenarios/{season}")
def playoff_scenarios(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Final-week playoff scenarios with live scores, cached for a minute so
    page refreshes don't hammer Sleeper/ESPN. Serves the last good copy if
    either is unreachable."""
    cached = _scenario_cache.get(season)
    if cached and time.monotonic() - cached[0] < _SCENARIO_TTL_SECONDS:
        return cached[1]
    row = con.execute(
        "SELECT league_id, playoff_week_start FROM leagues WHERE season = ?", (season,)
    ).fetchone()
    if not row:
        return {"season": season, "ready": False, "message": "No data for that season.", "teams": []}
    try:
        result = get_playoff_scenarios(con, row[0], season, row[1])
    except httpx.HTTPError as e:
        log.warning("Playoff scenarios live fetch failed: %r", e)
        if cached:
            return cached[1]
        # Name the source that failed: it's the only way to diagnose this from outside the server
        status = getattr(getattr(e, "response", None), "status_code", None)
        try:
            source = e.request.url.host
        except RuntimeError:  # httpx raises this when no request is attached
            source = "unknown source"
        raise HTTPException(
            status_code=503,
            detail=f"Live scores are unavailable right now ({source}: {status or type(e).__name__}). Try again shortly.",
        )
    _scenario_cache[season] = (time.monotonic(), result)
    return result


@router.get("/playoff-spotlight")
def playoff_spotlight(con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Whether the homepage and sidebar should promote Playoff Scenarios right now."""
    return {"show": is_spotlight_week(con)}


@router.get("/rtb/{season}")
def rtb_by_season(season: int, con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Race to the Bottom standings for a single season."""
    rows = get_race_to_bottom(con, season)
    return {"season": season, "rows": rows}


@router.get("/rtb/history")
def rtb_history(con: sqlite3.Connection = Depends(get_db)) -> dict:
    """Historical Race to the Bottom results across all seasons."""
    all_rtb = get_rtb_history(con)
    if not all_rtb:
        return {"rows": [], "seasons": [], "owner_grid": []}

    # Build owner-level summary
    owner_data: dict[str, dict] = defaultdict(lambda: {"seasons": [], "picks": [], "optimal_pts": []})
    for r in all_rtb:
        owner_data[r["owner"]]["seasons"].append(r["season"])
        owner_data[r["owner"]]["picks"].append(r["draft_pick"])
        owner_data[r["owner"]]["optimal_pts"].append(r["optimal_pts"])

    summary = []
    for owner, d in owner_data.items():
        picks = d["picks"]
        summary.append({
            "owner": owner,
            "appearances": len(d["seasons"]),
            "best_pick": f"#{min(picks)}",
            "avg_pick": f"#{sum(picks) / len(picks):.1f}",
            "seasons": ", ".join(str(s) for s in sorted(d["seasons"])),
        })
    summary.sort(key=lambda r: -r["appearances"])

    # Build season-by-season pick grid
    seasons_sorted = sorted({r["season"] for r in all_rtb})
    owners_sorted = sorted(owner_data.keys())
    owner_grid = []
    for owner in owners_sorted:
        row: dict = {"owner": owner}
        pick_by_season = dict(zip(owner_data[owner]["seasons"], owner_data[owner]["picks"]))
        for s in seasons_sorted:
            row[str(s)] = f"#{pick_by_season[s]}" if s in pick_by_season else "—"
        owner_grid.append(row)

    return {
        "rows": all_rtb,
        "seasons": [str(s) for s in seasons_sorted],
        "summary": summary,
        "owner_grid": owner_grid,
    }
