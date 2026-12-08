# errors.md - Error Log & Known Issues

This file tracks bugs, API quirks, unexpected data shapes, and unresolved issues. Claude Code should read this before touching any module that appears here, and add entries whenever something unexpected is encountered.

---

## How to Use This File

- **Add an entry** any time an API response behaves unexpectedly, a bug is found, or a workaround is applied
- **Mark resolved** entries with `[RESOLVED]` and the date -- do not delete them (history is valuable)
- **Reference entries** by their ID (e.g., `ERR-001`) in code comments when a workaround is in place

---

## Open Issues

### ERR-011: FantasyCalc renamed its draft picks, silently zeroing its draft capital -- CHECK ON THE NEXT DYNASTY RUN
**Date:** 2026-12-08
**Severity:** Medium
**Module:** `fantasy_analyzer/scraping/fantasycalc.py`, `.github/workflows/dynasty-refresh.yml`
**Status:** Fixed and in production 2026-12-08 -- verify at the `championship` refresh (mid-January 2027)

**Description:**
FantasyCalc showed no draft capital from the 2026-09-23 (Week 1) refresh on, which also watered down draft capital in Overall. The workflow reported success each time.

**Root Cause:**
Pick names changed from "2027 Pick 1.01" to "2027 1st (Early)" / "2028 1st". The parser matched none, so zero picks were stored.

**Workaround / Fix:**
The importer reads the new names, and `snapshot-dynasty` exits 1 ("No draft pick values for: ...") if any source has player values but no picks. The Week 1 fantasycalc/overall snapshots were rebuilt from 2026-09-23 data with December pick prices (an estimate).

**Check at the next run:**
1. The workflow succeeds. If it fails with "No draft pick values for: X", source X renamed its picks again.
2. On the Dynasty tab, FantasyCalc, KTC and DynastyProcess each show non-zero draft capital. The guard only catches a source losing ALL its picks, so also look for one that has lost only some seasons or rounds.

**Code Reference:**
`fantasycalc.py::pick_values`, `dynasty_rankings.py::sources_missing_picks`, `cli.py::_run_snapshot_dynasty`

---

### ERR-009: Cloudflare Worker trigger fired on Mondays (before Monday Night Football), twice
**Date:** 2026-11-11
**Severity:** Medium
**Module:** Cloudflare Worker `nnbe-weekly-refresh-trigger` (outside this repo; dispatches `.github/workflows/weekly-refresh.yml`)
**Status:** In Progress -- user fixed the Worker 2026-11-12; verify one on-time run on Tue 2026-11-17

**Description:**
Since 2026-10-12 the Worker dispatched the weekly refresh every Monday at 10:30 and 11:30 UTC instead of once on Tuesday. A Monday run treats the week as complete (any `points > 0` counts, true after Sunday's games), so it built a premature recap before Monday Night Football that Tuesday's GitHub-cron run later overwrote.

**Root Cause:**
Cloudflare cron numbers weekdays with Sunday = 1, so the `2` in `30 10,11 * * 2` meant Monday (GitHub/Unix: 2 = Tuesday). Both UTC hours fired because a temporary `FORCE_RUN=1` test variable was left set, which skips the Worker's own 6am-New-York guard.

**Workaround / Fix:**
Worker code now checks "Tuesday, 6:30 New York time" itself (so the cron can be `*/30 * * * *` and weekday numbering no longer matters; one firing per week in both EDT and EST, tested in node), and the test `fetch` handler and `FORCE_RUN` were removed. Still open: after a clean Tuesday run, remove the `schedule:` block from weekly-refresh.yml so GitHub's late cron stops duplicating it. See [[project_scheduling_and_cloudflare]].

**Code Reference:**
Worker lives in the Cloudflare dashboard (not in git); `.github/workflows/weekly-refresh.yml`

---

---

## Issue Template

```
### ERR-XXX: Short description
**Date:** YYYY-MM-DD
**Severity:** Low | Medium | High | Blocking
**Module:** fantasy_analyzer/...
**Status:** Open | In Progress | Resolved

**Description:**
What happened and where.

**Reproduction:**
How to reproduce it (league ID, week, endpoint, etc.).

**Root Cause:**
What caused it (if known).

**Workaround / Fix:**
What was done to handle it. If a workaround, note what a proper fix would look like.

**Code Reference:**
File and line number where workaround is applied, if any.
```

---

## Known Sleeper API Quirks (Pre-documented)

These are issues documented in advance based on known Sleeper API behavior. They are not bugs in this project, but edge cases to handle defensively.

### QUIRK-001: Matchup pairing requires client-side grouping
**Endpoint:** `GET /league/{league_id}/matchups/{week}`
**Description:** The response is a flat list of roster objects, each with a `matchup_id`. Teams in the same matchup share the same `matchup_id`. There is no direct "home vs away" structure. You must `groupby('matchup_id')` and pair the two rosters yourself.
**Handling:** Always group by `matchup_id` and assert exactly 2 teams per group (except bye weeks in playoffs where one team may be missing).

---

### QUIRK-002: Playoff weeks may have null scores
**Endpoint:** `GET /league/{league_id}/matchups/{week}`
**Description:** Teams eliminated in the first playoff round may appear in later weeks with `null` or `0` points if they are in a consolation bracket that was not played. Some leagues do not run out a full bracket.
**Handling:** Treat `null` points as 0 for storage. Flag these in analysis as "did not play" rather than actual 0-point performances.

---

### QUIRK-003: `/players/nfl` returns a very large payload
**Endpoint:** `GET /players/nfl`
**Description:** This endpoint returns metadata for all players across all sports Sleeper supports (NFL, NBA, etc. depending on version). The payload can be 10MB+.
**Handling:** Cache to `data/players.json` immediately. Filter on load: keep only records where `sport == "nfl"`. Refresh no more than once per week.

---

### QUIRK-004: Draft pick objects in trades are inconsistently shaped
**Endpoint:** `GET /league/{league_id}/transactions/{week}`
**Description:** In the `draft_picks` array of a trade transaction, picks sometimes include `season` as a string and sometimes as an integer. The `round` field is always an integer. Some picks lack `previous_owner_id` if they were never previously traded.
**Handling:** Always cast `season` to `int`. Default `previous_owner_id` to `None` if absent. Validate pick objects before inserting and log any that are missing required fields.

---

### QUIRK-005: Commissioner transactions can be ignored
**Endpoint:** `GET /league/{league_id}/transactions/{week}`
**Description:** Transactions with `type == "commissioner"` represent manual adjustments made by the league commissioner (score corrections, etc.). These are not player movement events and should not appear in trade trees or waiver analysis.
**Handling:** Filter out all `type == "commissioner"` records before processing.

---

### QUIRK-006: `previous_league_id` may be "0" or null for the founding season
**Endpoint:** `GET /league/{league_id}`
**Description:** When walking the season chain backward via `previous_league_id`, the oldest season will have this field set to `"0"` (a string zero) or `null`. Both indicate the end of the chain.
**Handling:** Stop chain traversal when `previous_league_id` is `null`, `"0"`, or `0`.

---

### QUIRK-007: User display names and avatar IDs can change between seasons
**Endpoint:** `GET /league/{league_id}/users`
**Description:** A user's `display_name` and team name (`metadata.team_name`) are mutable -- owners rename their teams every season. The only stable identifier is `user_id`.
**Handling:** Always join on `user_id`. Store display names per-season for historical accuracy but use `user_id` as the primary key in the `owners` table.

---

## Resolved Issues

### ERR-001: Trade tree resolved a traded pick to the wrong drafted player
**Date:** 2026-09-23
**Severity:** Medium
**Module:** `fantasy_analyzer/analysis/transactions.py` (`build_deep_trade_tree`)
**Status:** [RESOLVED] 2026-09-23

**Description:**
The Turo/Chris Trey McBride trade tree showed the wrong player for a traded 2024 1st-round pick. Root cause: the code assumed `draft_slot == original_roster_id` when matching a traded pick to whoever was drafted with it. `draft_slot` is a per-season lottery/standings-order position (from Sleeper's `slot_to_roster_id` on the draft object), completely unrelated to `roster_id` numbering — the two only coincidentally line up sometimes.

**Reproduction:**
2024 draft, league 1049028752438616064: pick with `original_roster_id=4` (Chris) actually sat in `draft_slot=2` per Sleeper's live `slot_to_roster_id`, not slot 4.

**Root Cause:**
`Draft.slot_to_roster_id` was never ingested at all — the league drafts-list endpoint (`GET /league/{id}/drafts`) omits this field; only the single-draft-detail endpoint (`GET /draft/{id}`) has it, and nothing called that endpoint.

**Workaround / Fix:**
Added `get_draft()` client method (single-draft detail), stored `slot_to_roster_id_json` on the `drafts` table, and translate `original_roster_id -> draft_slot` via that mapping before the `pick_drafted` lookup. See [[project_nnbe_state]] session recap 2026-09-21 to 2026-09-23 for the full fix.

**Code Reference:**
`fantasy_analyzer/analysis/transactions.py`, `fantasy_analyzer/api/sleeper.py::get_draft`, `fantasy_analyzer/db/schema.py` (`drafts.slot_to_roster_id_json`)

---

### ERR-002: FantasyPros weekly projections silently starved to top-10-per-position
**Date:** 2026-09-22
**Severity:** High
**Module:** `fantasy_analyzer/scraping/fantasypros.py` (removed), `fantasy_analyzer/analysis/roster_quality.py`
**Status:** [RESOLVED] 2026-09-22

**Description:**
Power Rankings' roster-quality component and (once built) the Weekly Preview panel both depend on broad player-projection coverage. FantasyPros' free weekly projections page now only serves the top 10 players per position in raw HTML (the rest is gated behind their paid MVP tier). A team whose real stars weren't in that top-10 cut looked like the league's worst roster overnight.

**Reproduction:**
Week 2, 2026: only 40 total projections scraped league-wide (10 per position x 4 positions), vs. 380 accumulated for week 1 — but week 1's total was itself an illusion, accumulated via upsert across ~8 separate preseason scrapes each independently capped at ~10/position, not one genuinely complete pull.

**Root Cause:**
FantasyPros added (or already had, undetected) an MVP paywall on their public projections page. Confirmed live by fetching the page directly and counting `<tr>` rows.

**Workaround / Fix:**
Replaced entirely with Sleeper's own undocumented projections endpoints (season-long for the Power Rankings roster-quality prior, per-week for anything week-specific) — no cap, ~1400 players season-long / ~900-1000 per week. See [[project_sleeper_projections_gotchas]].

**Code Reference:**
`fantasy_analyzer/scraping/sleeper_projections.py`, `fantasy_analyzer/analysis/roster_quality.py`

---

### ERR-003: AI-generated weekly narratives silently returned zero, no visible failure
**Date:** 2026-09-23
**Severity:** Low
**Module:** `fantasy_analyzer/scraping/narratives.py` (`_call_claude`)
**Status:** [RESOLVED] 2026-09-23

**Description:**
After fixing an invalid API key, the GitHub Actions workflow step still reported success but `weekly_narratives` stayed empty. Claude's response was wrapped in a ` ```json ` markdown code fence despite the system prompt explicitly saying not to, breaking `json.loads()` — caught by a broad `except Exception` (by design, so a bad LLM response never crashes the cron job), which meant the real cause only showed up as a one-line warning in the raw logs, not a workflow failure.

**Workaround / Fix:**
Prefill the assistant turn with `"["` (strongly discourages the fence in practice) plus defensive fence-stripping as a backup, and log the raw response text (truncated) on any future parse failure instead of just the exception message.

**Code Reference:**
`fantasy_analyzer/scraping/narratives.py::_call_claude`, `_strip_code_fence`

---

### ERR-004: Weekly Preview showed an injured player's healthy season rate instead of dropping him
**Date:** 2026-09-23
**Severity:** Medium
**Module:** `fantasy_analyzer/analysis/weekly_digest.py`, `fantasy_analyzer/scraping/narratives.py`
**Status:** [RESOLVED] 2026-09-23

**Description:**
Jayden Daniels (doubtful, dislocated elbow) still appeared as a top projected contributor in both the Weekly Preview's projected matchup total and the AI narrative's "key players" list.

**Root Cause:**
Both queried `player_season_projections` (a rest-of-season average with no per-week injury awareness) instead of Sleeper's per-week endpoint, where an injured/inactive player simply has no projection at all that week.

**Workaround / Fix:**
Switched `_projected_lineup_total` and the narrative's `roster_context`/`_player_perf` to the per-week `player_projections` table. `compute_roster_quality` (Power Rankings) intentionally stays on the season-long average — that one's a longer-run signal, not meant to react to one week's injury news.

**Code Reference:**
`fantasy_analyzer/analysis/weekly_digest.py::_projected_lineup_total`, `fantasy_analyzer/scraping/narratives.py::_player_perf`, `roster_context`

### ERR-005: Starters Sleeper never projected were counted as "0 projected" (Tom Brady 2021)
**Date:** 2026-11-11
**Severity:** High
**Module:** `fantasy_analyzer/analysis/projection_performance.py`, `weekly_digest.team_actual_vs_projected`
**Status:** [RESOLVED] 2026-11-11

**Description:**
Turo's 2021 looked like the league's best vs-projection season (+182). Tom Brady (13 starts, 314 pts) had no weekly Sleeper projection, so every Brady point counted as pure over-performance. Same for Roethlisberger, Antonio Brown, Ruggs (31 starter-weeks, 567 pts, all 2021).

**Reproduction:**
`player_projections` for season 2021 has no rows for player_ids 167 (Brady), 138, 536, 6789; Sleeper's 2021 weekly feed returns records for them with only `adp_dd_ppr: 1000`.

**Root Cause:**
Sleeper drops players who later retire or get released from its old weekly feeds, and a missing projection was treated as 0.

**Workaround / Fix:**
Starters with no weekly projection who scored now use their season-long per-game rate as a stand-in (marked `*`); inactive starters or ones with no season rate are left out (n/p). `store_week_projections` is upsert-only (test added) so future retirements can't punch holes in saved weeks. Turo 2021: +182 -> -72 raw. See [[project_sleeper_projections_gotchas]].

**Code Reference:**
`weekly_digest.py::team_actual_vs_projected`, `projection_performance.py::get_owner_player_performance`, `scraping/sleeper_projections.py::store_week_projections`

---

### ERR-006: Sleeper's historical QB `pts_ppr` ran ~2 pts/game above NNBE scoring (every QB "under-performed")
**Date:** 2026-11-12
**Severity:** High
**Module:** `fantasy_analyzer/scraping/sleeper_projections.py`
**Status:** [RESOLVED] 2026-11-12

**Description:**
The History "top 10 under projection" list was ten quarterbacks, and QBs averaged -2.3 to -4.6 pts per start under projection in 2021-2025.

**Reproduction:**
Compare any historical week's QB `pts_ppr` with points rebuilt from the same projected stat line under NNBE scoring: QB gap +1.9 to +2.4/game; RB/WR/TE gap 0.00; QBs' actual stats gap 0.00. League-wide (every fantasy-relevant NFL QB) shows the same shortfall as NNBE's starters, so it is not owner behavior or league scoring (identical in all six seasons).

**Root Cause:**
Sleeper's historical weekly QB `pts_ppr` includes ~0.1 x projected pass first downs that NNBE never awards. The live 2026 weekly feed and the season-long feed don't have it.

**Workaround / Fix:**
Projected points are rebuilt from the projected stat line under the league's `scoring_settings` (`score_stats`, `fetch_scoring_settings`, NNBE defaults as fallback); `pts_ppr` is only the "a real projection exists" marker. All stored 2021-2026 weeks and season-long rates re-scored. QB bias now 2023-2026 within +/-0.2; 2021-22 still -2.1/-1.5 (QB projections were also optimistic those years).

**Code Reference:**
`scraping/sleeper_projections.py` (`score_stats`, `fetch_week_projections`, `fetch_season_projections`), `cli.py::_run_scrape_projections`

---

### ERR-007: Luck-o-Meter disagreed between Home and Playoff Picture
**Date:** 2026-09-30
**Severity:** Low
**Module:** `frontend/src/pages/Home.jsx`, `frontend/src/pages/InSeason.jsx`, `backend/routers/in_season.py`
**Status:** [RESOLVED] 2026-09-30

**Description:**
Casey read "Unlucky" on Home and "Average" on the Playoff Picture from the same data.

**Root Cause:**
Both pages call `/api/in-season/snapshot/{season}` but each re-derived its own verdict from raw `luck_diff` with different thresholds (Home +/-0.3, In-Season 0.5/1.5), so a value like -0.4 landed on opposite sides.

**Workaround / Fix:**
The endpoint attaches `luck_verdict` from the one canonical `_luck_verdict()`; both pages render it. Lesson: a classification shown on two pages is computed once on the backend.

**Code Reference:**
`backend/routers/in_season.py::standings_snapshot`, `tests/test_in_season_router.py`

---

### ERR-008: Weekly recap silently missing after the scrape reported success
**Date:** 2026-10-07
**Severity:** Medium
**Module:** `fantasy_analyzer/scraping/narratives.py` (`_call_claude`)
**Status:** [RESOLVED] 2026-10-07

**Description:**
Week 3's recap (and again week 4's) was missing while the same run's preview generated. Data-prep (`_build_recap_facts`) was fine.

**Root Cause:**
One Claude call per kind, one attempt, every failure swallowed to a log line. The Anthropic SDK retries network/429/5xx but not a 200 whose body isn't valid JSON.

**Workaround / Fix:**
Up to 3 attempts with backoff, `max_tokens` 4096, error type/stop_reason logged, and the CLI emits a GitHub Actions `::warning::` annotation when a kind stores 0 matchups (the scrape step is `continue-on-error`, so the run stays green). Retry test added.

**Code Reference:**
`narratives.py::_call_claude`, `cli.py::_run_scrape_projections`

---

### ERR-010: Power Rankings movement arrows understated real movement
**Date:** 2026-10 (mid-month)
**Severity:** Medium
**Module:** `fantasy_analyzer/analysis/power_rankings.py`
**Status:** [RESOLVED] 2026-10

**Description:**
A team that really fell #1 -> #3 showed no arrow; most teams showed no movement.

**Root Cause:**
Last week's baseline reused THIS week's remaining-schedule score and phase weights. With roster quality, those are ~75% of the composite, so almost nothing could move.

**Workaround / Fix:**
Baseline now uses last week's games, remaining schedule and phase weights (roster quality is still today's value in both -- it can't be rewound). It is recomputed from stored weekly data, never a snapshot of a prior run. Regression test fails on the old logic.

**Code Reference:**
`power_rankings.py::compute_power_rankings`, `tests/test_power_rankings.py::TestTrendIsVersusLastWeek`

---

---

## Error Severity Guide

| Severity | Meaning |
|---|---|
| **Low** | Cosmetic or edge case -- does not affect core analysis |
| **Medium** | Affects some data accuracy but workaround is in place |
| **High** | Affects core features; needs a real fix soon |
| **Blocking** | Prevents ingestion or analysis from running at all |
