"""CLI entry point — argument parsing and command dispatch."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from fantasy_analyzer.db.schema import apply_migrations
from fantasy_analyzer.ingest import run_ingest


def load_config(path: str = "config.yaml") -> dict:
    """Load and return the YAML config."""
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="fantasy-analyzer",
        description="NNBE Fantasy Football historical analyzer",
    )
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--log-level", default=None, help="Override log level (DEBUG, INFO, WARNING)")

    sub = parser.add_subparsers(dest="command", required=True)

    # ingest
    ingest_p = sub.add_parser("ingest", help="Pull data from Sleeper and store locally")
    ingest_p.add_argument("--league-id", default=None, help="Ingest a single league ID only")
    ingest_p.add_argument("--skip-players", action="store_true", help="Skip refreshing the player cache")

    # scrape-projections
    scrape_p = sub.add_parser(
        "scrape-projections",
        help="Scrape FantasyPros weekly projections and refresh Sleeper rosters",
    )
    scrape_p.add_argument("--season", type=int, default=None, help="Season year (default: auto-detect)")
    scrape_p.add_argument("--week",   type=int, default=None, help="NFL week to scrape (default: auto-detect)")

    # scrape-dynasty
    sub.add_parser(
        "scrape-dynasty",
        help="Fetch DynastyProcess player + pick values and refresh Sleeper rosters",
    )

    # scrape-fantasycalc
    sub.add_parser(
        "scrape-fantasycalc",
        help="Fetch FantasyCalc player + pick values and refresh Sleeper rosters",
    )

    # scrape-ktc
    sub.add_parser(
        "scrape-ktc",
        help="Fetch KeepTradeCut player + pick values and refresh Sleeper rosters",
    )

    # scrape-dynasty-sources
    dynasty_src_p = sub.add_parser(
        "scrape-dynasty-sources",
        help="Fetch KTC, FantasyCalc, and Dynasty Daddy roster values concurrently",
    )
    dynasty_src_p.add_argument("--season", type=int, default=None, help="Season year (default: most recent)")

    # snapshot-dynasty
    from fantasy_analyzer.analysis.dynasty_rankings import CHECKPOINTS
    snapshot_p = sub.add_parser(
        "snapshot-dynasty",
        help="Freeze the current dynasty rankings under a named checkpoint for later comparison",
    )
    snapshot_p.add_argument("--checkpoint", required=True, choices=CHECKPOINTS)

    # report
    report_p = sub.add_parser("report", help="Show analysis reports")
    report_sub = report_p.add_subparsers(dest="report_type", required=True)

    standings_p = report_sub.add_parser("standings", help="All-time or single-season standings")
    standings_p.add_argument("--season", type=int, default=None, help="Show a specific season (default: all-time)")
    standings_p.add_argument("--all-seasons", action="store_true", help="Show champion/last-place for each season")

    args = parser.parse_args()
    cfg = load_config(args.config)

    log_level = args.log_level or cfg.get("settings", {}).get("log_level", "INFO")
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    )
    # Suppress httpx info noise for report commands
    if args.command == "report":
        logging.getLogger("httpx").setLevel(logging.WARNING)

    db_path = cfg.get("settings", {}).get("db_path", "data/league.db")

    # Scraper/report commands connect to db_path directly with sqlite3, bypassing
    # the migrations `ingest`/FastAPI startup normally run — apply them here too,
    # otherwise a freshly-checked-out league.db (committed pre-migration) errors
    # with "no such column" the first time a scraper that expects a new column runs.
    if args.command != "ingest":
        asyncio.run(apply_migrations(db_path))

    if args.command == "ingest":
        asyncio.run(
            run_ingest(
                cfg=cfg,
                single_league_id=args.league_id,
                skip_players=args.skip_players,
            )
        )

    elif args.command == "scrape-projections":
        _run_scrape_projections(args, db_path)

    elif args.command == "scrape-dynasty":
        _run_scrape_dynasty(db_path, cfg)

    elif args.command == "scrape-fantasycalc":
        _run_scrape_fantasycalc(db_path)

    elif args.command == "scrape-ktc":
        _run_scrape_ktc(db_path, cfg)

    elif args.command == "scrape-dynasty-sources":
        _run_scrape_dynasty_sources(args, db_path, cfg)

    elif args.command == "snapshot-dynasty":
        _run_snapshot_dynasty(args, db_path)

    elif args.command == "report":
        con = sqlite3.connect(db_path)
        try:
            _run_report(args, con)
        finally:
            con.close()


def _run_scrape_projections(args: argparse.Namespace, db_path: str) -> None:
    """Refresh current rosters and Sleeper's projections: season-long (the
    roster-quality prior) and per-week (this-week-accurate matchup previews
    and recap comparisons, replacing FantasyPros' paywall-limited scrape)."""
    from fantasy_analyzer.scraping.fantasypros import update_current_rosters
    from fantasy_analyzer.scraping.sleeper_projections import (
        fetch_scoring_settings, run_season_projections_scrape, run_week_projections_scrape, run_bye_week_scrape,
    )
    from fantasy_analyzer.scraping.nfl_schedule import run_schedule_scrape
    from fantasy_analyzer.scraping.narratives import run_recap_narratives, run_preview_narratives

    con = sqlite3.connect(db_path)
    try:
        # Auto-detect season: prefer in_season, fall back to most recent
        season = args.season
        if not season:
            row = con.execute(
                "SELECT season FROM leagues WHERE status IN ('in_season','drafting') ORDER BY season DESC LIMIT 1"
            ).fetchone()
            if row:
                season = row[0]
            else:
                row = con.execute("SELECT MAX(season) FROM leagues").fetchone()
                season = row[0] if row and row[0] else datetime.now(timezone.utc).year

        # Auto-detect week: next week after the last completed week
        week = args.week
        if not week:
            row = con.execute(
                "SELECT MAX(week) FROM matchups WHERE season=? AND points IS NOT NULL AND points > 0",
                (season,),
            ).fetchone()
            week = (row[0] or 0) + 1

        # Get league_id + playoff_week_start for this season
        row = con.execute(
            "SELECT league_id, playoff_week_start FROM leagues WHERE season = ? ORDER BY rowid DESC LIMIT 1",
            (season,),
        ).fetchone()
        if not row:
            print(f"No league found for season {season}", file=sys.stderr)
            sys.exit(1)
        league_id, pws = row

        print(f"Season {season} — refreshing rosters and scraping week {week} projections")

        roster_count = update_current_rosters(con, league_id)
        print(f"  Rosters: {roster_count} player-roster entries updated")

        # Projections are rebuilt from Sleeper's stat lines under OUR league's scoring, not its pts_ppr
        scoring = fetch_scoring_settings(league_id)

        season_proj_count = run_season_projections_scrape(con, season, scoring)
        print(f"  Season-long projections: {season_proj_count} players stored (roster quality prior)")

        bye_count = run_bye_week_scrape(con, season, week)
        print(f"  Bye weeks: {bye_count} teams on bye in week {week}")

        # Per-week projections and schedule slots for both the just-completed
        # week (recap narratives) and the upcoming week (preview narratives).
        for wk in {week - 1, week}:
            if wk >= 1:
                wk_proj_count = run_week_projections_scrape(con, season, wk, scoring)
                print(f"  Week {wk} projections: {wk_proj_count} players stored")
                slot_count = run_schedule_scrape(con, season, wk)
                print(f"  Schedule slots: {slot_count} teams for week {wk}")

        recap_count = run_recap_narratives(con, league_id, season)
        print(f"  Recap narratives: {recap_count} matchups")
        if recap_count == 0:
            print("::warning::Recap narratives: 0 matchups generated (see Claude warnings above)")

        preview_count = run_preview_narratives(con, league_id, season, pws)
        print(f"  Preview narratives: {preview_count} matchups")
        if preview_count == 0:
            print("::warning::Preview narratives: 0 matchups generated (see Claude warnings above)")
    finally:
        con.close()


def _run_scrape_dynasty(db_path: str, cfg: dict) -> None:
    """Fetch DynastyProcess values and refresh Sleeper rosters."""
    from fantasy_analyzer.scraping.dynastyprocess import run_dynasty_scrape
    from fantasy_analyzer.scraping.fantasypros import update_current_rosters

    con = sqlite3.connect(db_path)
    try:
        # Get the active/most recent league_id to refresh rosters
        row = con.execute(
            "SELECT league_id FROM leagues ORDER BY season DESC LIMIT 1"
        ).fetchone()
        if row:
            roster_count = update_current_rosters(con, row[0])
            print(f"  Rosters: {roster_count} player-roster entries updated")

        players_stored, picks_stored = run_dynasty_scrape(con)
        print(f"  Dynasty values: {players_stored} players, {picks_stored} picks stored")
    finally:
        con.close()


def _run_scrape_fantasycalc(db_path: str) -> None:
    """Fetch FantasyCalc values and refresh Sleeper rosters."""
    from fantasy_analyzer.scraping.fantasycalc import run_fantasycalc_scrape
    from fantasy_analyzer.scraping.fantasypros import update_current_rosters

    con = sqlite3.connect(db_path)
    try:
        # Get the active/most recent league_id to refresh rosters
        row = con.execute(
            "SELECT league_id FROM leagues ORDER BY season DESC LIMIT 1"
        ).fetchone()
        if row:
            roster_count = update_current_rosters(con, row[0])
            print(f"  Rosters: {roster_count} player-roster entries updated")

        players_stored, picks_stored = run_fantasycalc_scrape(con)
        print(f"  FantasyCalc values: {players_stored} players, {picks_stored} picks stored")
    finally:
        con.close()


def _run_scrape_ktc(db_path: str, cfg: dict) -> None:
    """Fetch KeepTradeCut values (via our Sleeper-synced league page) and refresh rosters."""
    from fantasy_analyzer.api.sleeper import SleeperClient
    from fantasy_analyzer.scraping.ktc import run_ktc_scrape
    from fantasy_analyzer.scraping.fantasypros import update_current_rosters

    settings = cfg.get("settings", {})
    players_cache = settings.get("player_cache_path", "data/players.json")
    ttl_days = settings.get("player_cache_ttl_days", 7)
    api_delay = settings.get("api_delay_seconds", 0.5)

    # KTC has no sleeperId on its player rows, so matching relies on fuzzy name
    # lookup against this cache. It's gitignored (10MB+), so a fresh checkout
    # (e.g. CI) won't have it -- fetch it here rather than silently matching
    # almost nothing via player_aliases.json alone.
    asyncio.run(SleeperClient(delay=api_delay).get_players(Path(players_cache), ttl_days))

    con = sqlite3.connect(db_path)
    try:
        # KTC's league sync URL takes our own Sleeper league_id directly
        row = con.execute(
            "SELECT league_id FROM leagues ORDER BY season DESC LIMIT 1"
        ).fetchone()
        if not row:
            print("No league found", file=sys.stderr)
            sys.exit(1)
        league_id = row[0]

        roster_count = update_current_rosters(con, league_id)
        print(f"  Rosters: {roster_count} player-roster entries updated")

        players_stored, picks_stored = run_ktc_scrape(con, league_id, players_cache_path=players_cache)
        print(f"  KTC values: {players_stored} players, {picks_stored} picks stored")
    finally:
        con.close()


def _run_scrape_dynasty_sources(args: argparse.Namespace, db_path: str, cfg: dict) -> None:
    """Fetch KTC, FantasyCalc, and Dynasty Daddy roster values concurrently."""
    from fantasy_analyzer.rankings.dynasty_sources import fetch_all_sources

    con = sqlite3.connect(db_path)
    try:
        season = getattr(args, "season", None)
        if not season:
            row = con.execute("SELECT MAX(season) FROM leagues").fetchone()
            season = row[0] if row and row[0] else datetime.now(timezone.utc).year

        row = con.execute(
            "SELECT league_id FROM leagues WHERE season = ? ORDER BY rowid DESC LIMIT 1",
            (season,),
        ).fetchone()
        if not row:
            print(f"No league found for season {season}", file=sys.stderr)
            sys.exit(1)
        league_id = row[0]
    finally:
        con.close()

    players_cache = cfg.get("settings", {}).get("player_cache_path", "data/players.json")
    print(f"Fetching dynasty sources for season {season} (league {league_id})…")

    results = asyncio.run(
        fetch_all_sources(
            league_id=league_id,
            season=season,
            db_path=db_path,
            players_cache_path=players_cache,
        )
    )

    if not results:
        print("All sources failed — check errors.md for details", file=sys.stderr)
        sys.exit(1)

    for r in results:
        print(f"\n  [{r['source']}] fetched at {r['fetched_at']}")
        ranked = sorted(r["owner_ranks"].items(), key=lambda x: x[1])
        con2 = sqlite3.connect(db_path)
        try:
            name_map = dict(con2.execute("SELECT user_id, canonical_name FROM owners").fetchall())
        finally:
            con2.close()
        for uid, rank in ranked:
            name = name_map.get(uid, uid)
            value = r["owner_values"].get(uid, 0)
            print(f"    {rank:2}. {name:<12} {value:,.0f}")


def _run_snapshot_dynasty(args: argparse.Namespace, db_path: str) -> None:
    """Freeze the current dynasty rankings under a named checkpoint."""
    from fantasy_analyzer.analysis.dynasty_rankings import (
        snapshot_dynasty_rankings,
        sources_missing_picks,
    )

    con = sqlite3.connect(db_path)
    try:
        row = con.execute(
            "SELECT league_id, season FROM leagues ORDER BY season DESC LIMIT 1"
        ).fetchone()
        if not row:
            print("No league found", file=sys.stderr)
            sys.exit(1)
        league_id, season = row

        # Fail the refresh workflow before it commits rankings with zeroed draft capital
        missing = sources_missing_picks(con)
        if missing:
            print(f"No draft pick values for: {', '.join(missing)}. Nothing snapshotted.", file=sys.stderr)
            sys.exit(1)

        snapshot_dynasty_rankings(con, league_id, season, args.checkpoint)
        print(f"  Snapshotted dynasty rankings: {args.checkpoint} ({season})")
    finally:
        con.close()


def _run_report(args: argparse.Namespace, con: sqlite3.Connection) -> None:
    """Dispatch to the appropriate report function."""
    from fantasy_analyzer.reports.terminal import (
        show_all_time_standings,
        show_season_standings,
        show_all_seasons_summary,
    )
    from fantasy_analyzer.analysis.history import get_available_seasons

    if args.report_type == "standings":
        if args.all_seasons:
            show_all_seasons_summary(con)
        elif args.season is not None:
            available = get_available_seasons(con)
            if args.season not in available:
                print(f"No data for season {args.season}. Available: {available}")
                sys.exit(1)
            show_season_standings(con, args.season)
        else:
            show_all_time_standings(con)


if __name__ == "__main__":
    main()
