/**
 * PlayoffScenarios.jsx — final-week playoff picture.
 *
 * Renders two panels:
 *   1. Most likely seeds: every team's projected seed, live score and odds per seed.
 *   2. By team: pick an owner to see which results give each seed, and which
 *      points margins would change it.
 *
 * Refreshes itself every minute while final-week games are unfinished.
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import LoadingSpinner from '../components/LoadingSpinner'

async function fetchJson(url) {
  const res = await fetch(url)
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Failed to fetch')
  return res.json()
}

const panel = { background: 'var(--bg-surface)', border: '1px solid var(--border)', borderRadius: '10px', overflow: 'hidden', marginBottom: '20px' }
const panelHeader = { padding: '12px 16px', borderBottom: '1px solid var(--border)', fontWeight: 600, color: 'var(--text-primary)' }
const th = { padding: '8px 8px', textAlign: 'left', letterSpacing: '1px', textTransform: 'uppercase', color: 'var(--text-faint)', background: 'var(--bg-page)', whiteSpace: 'nowrap' }
const td = { padding: '9px 8px', borderTop: '1px solid var(--border)', whiteSpace: 'nowrap', verticalAlign: 'top' }
const ODDS_LABELS = ['#1', '#2', '#3', '#4', '#5', '#6', 'Out']
const wrapTd = { ...td, whiteSpace: 'normal' }

const STATUS_COLOR = { Clinched: 'var(--green)', 'In on points': 'var(--green)', Alive: 'var(--gold)', Eliminated: 'var(--brand-red)' }

const seedLabel = seed => (seed ? `#${seed}` : 'Out')

// Never show a rounded 0% or 100% for something that isn't certain
function pct(p) {
  if (p === 0) return '—'
  if (p === 1) return '100%'
  if (p < 0.01) return '<1%'
  if (p > 0.99) return '>99%'
  return `${Math.round(p * 100)}%`
}

// A list of result combinations; anything past the first four is tucked away
function Ways({ ways }) {
  const item = w => <div key={w} style={{ marginBottom: '4px' }}>{w}</div>
  return (
    <div>
      {ways.slice(0, 4).map(item)}
      {ways.length > 4 && (
        <details>
          <summary style={{ cursor: 'pointer', color: 'var(--text-muted)' }}>{ways.length - 4} more ways</summary>
          {ways.slice(4).map(item)}
        </details>
      )}
    </div>
  )
}

function TeamDetail({ team, started }) {
  // Group the swings that share a points condition (same two teams)
  const groups = {}
  for (const s of team.swings) {
    const key = `${s.gainer}|${s.passed}`
    if (!groups[key]) groups[key] = { ...s, moves: [] }
    groups[key].moves.push(s)
  }
  const conditions = Object.values(groups)
  const when = started ? 'the rest of the week' : 'this week'

  return (
    <>
      <table className="nnbe-table" style={{ width: '100%', borderCollapse: 'collapse' }}>
        <thead className="nnbe-table-header-sm">
          <tr><th style={th}>Seed</th><th style={th}>Happens if (points order stays as it is)</th></tr>
        </thead>
        <tbody>
          {team.seeds.map(s => (
            <tr key={s.seed}>
              <td style={{ ...td, fontFamily: 'var(--font-display)', fontSize: '22px' }}>{seedLabel(s.seed)}</td>
              <td style={wrapTd}><Ways ways={s.ways} /></td>
            </tr>
          ))}
        </tbody>
      </table>

      {conditions.length > 0 && (
        <>
          <div style={{ ...panelHeader, borderTop: '1px solid var(--border)' }}>
            What a points swing would change
            <div className="fs-body" style={{ color: 'var(--text-muted)', fontWeight: 400 }}>
              Closest races first. Each one changes a single pair of teams.
            </div>
          </div>
          <table className="nnbe-table" style={{ width: '100%', borderCollapse: 'collapse' }}>
            <tbody>
              {conditions.map(c => (
                <tr key={`${c.gainer}|${c.passed}`}>
                  <td style={{ ...wrapTd, width: '40%' }}>
                    <strong>{c.gainer}</strong> outscores <strong>{c.passed}</strong> by more than <strong>{c.margin.toFixed(2)}</strong> {when}
                  </td>
                  <td style={wrapTd}>
                    {c.moves.map(m => (
                      <div key={`${m.from_seed}-${m.to_seed}`} style={{ display: 'flex', gap: '12px', marginBottom: '8px' }}>
                        <span style={{ whiteSpace: 'nowrap', fontWeight: 600, color: (m.to_seed || 99) < (m.from_seed || 99) ? 'var(--green)' : 'var(--brand-red)' }}>
                          {seedLabel(m.from_seed)} → {seedLabel(m.to_seed)}
                        </span>
                        <Ways ways={m.ways} />
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  )
}

export default function PlayoffScenarios() {
  const [selected, setSelected] = useState(null)
  const seasons = useQuery({ queryKey: ['inseason-seasons'], queryFn: () => fetchJson('/api/in-season/seasons') })
  const season = seasons.data?.seasons?.[0]

  const { data, isLoading, error } = useQuery({
    queryKey: ['playoff-scenarios', season],
    queryFn: () => fetchJson(`/api/in-season/playoff-scenarios/${season}`),
    enabled: Boolean(season),
    // Live refresh only while there are games left to finish
    refetchInterval: query => (query.state.data?.ready && !query.state.data.final ? 60_000 : false),
  })

  const failed = seasons.error || error
  if (seasons.isLoading || isLoading) return <LoadingSpinner />
  if (failed && !data) return <div style={{ color: 'var(--brand-red)' }}>Error: {failed.message}</div>
  if (!data?.ready) return <div style={{ color: 'var(--text-muted)' }}>{data?.message || 'No season data yet.'}</div>

  const team = data.teams.find(t => t.owner === selected) || data.teams.find(t => t.status === 'Alive') || data.teams[0]

  return (
    <div style={{ maxWidth: '900px' }}>
      <h1 style={{ fontFamily: 'var(--font-display)', fontSize: '32px', letterSpacing: '2px', color: 'var(--text-primary)' }}>
        Week {data.week} Playoff Scenarios
      </h1>
      <p className="fs-body" style={{ color: 'var(--text-muted)', marginBottom: '16px' }}>
        Seeds 1–4 go to the best records (points break ties). Seeds 5–6 go to the most points among everyone else.{' '}
        {data.final ? 'All games are final.' : `Scores refresh every minute — last update ${new Date(data.updated).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.`}
      </p>

      {data.assumed.length > 0 && (
        <div className="fs-body" style={{ ...panel, borderColor: 'var(--gold)', padding: '12px 16px', color: 'var(--text-muted)' }}>
          <strong style={{ color: 'var(--gold)' }}>Provisional: week {data.week - 1} isn't finished.</strong>{' '}
          Records and points below assume these results:
          {data.assumed.map(a => <div key={a}>{a}</div>)}
        </div>
      )}

      <div style={panel}>
        <div style={panelHeader}>{data.final ? 'Final seeds' : 'Most likely seeds'}</div>
        <div style={{ overflowX: 'auto' }}>
          {/* Wide screens get one column per seed; narrower ones get a single Odds column */}
          <table className="nnbe-table" style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead className="nnbe-table-header-sm">
              <tr>
                {['Seed', 'Team', `Week ${data.week}`].map(h => <th key={h} style={th}>{h}</th>)}
                {ODDS_LABELS.map(h => <th key={h} className="hidden lg:table-cell" style={th}>{h}</th>)}
                <th className="lg:hidden" style={th}>Odds</th>
              </tr>
            </thead>
            <tbody>
              {data.teams.map(t => (
                <tr key={t.owner} className="standings-row" onClick={() => setSelected(t.owner)} style={{ cursor: 'pointer' }}>
                  <td style={td}>
                    <div style={{ fontFamily: 'var(--font-display)', fontSize: '22px' }}>{seedLabel(t.projected_seed)}</div>
                    <span className="fs-body" style={{ display: 'inline-block', padding: '2px 7px', borderRadius: '6px', fontWeight: 700, color: STATUS_COLOR[t.status], background: `color-mix(in srgb, ${STATUS_COLOR[t.status]} 18%, transparent)` }}>
                      {t.status}
                    </span>
                  </td>
                  <td style={td}>
                    <div style={{ fontWeight: 600 }}>{t.owner}</div>
                    <div className="fs-label" style={{ color: 'var(--text-muted)' }}>{t.wins}-{t.losses} · {t.points_for.toFixed(2)}</div>
                  </td>
                  <td style={td}>
                    {data.started && <div>{t.week_points.toFixed(2)}</div>}
                    {!data.final && <div className="fs-label" style={{ color: 'var(--text-muted)' }}>proj {t.week_projected.toFixed(1)}</div>}
                    <div className="fs-label" style={{ color: 'var(--text-faint)' }}>vs {t.opponent}</div>
                  </td>
                  {t.odds.map((p, i) => (
                    <td key={i} className="hidden lg:table-cell" style={{ ...td, color: p ? 'var(--text-primary)' : 'var(--text-faint)', fontWeight: p >= 0.5 ? 700 : 400 }}>{pct(p)}</td>
                  ))}
                  <td className="lg:hidden" style={td}>
                    {t.odds.map((p, i) => p > 0 && (
                      <div key={i} style={{ fontWeight: p >= 0.5 ? 700 : 400 }}>
                        <span style={{ color: 'var(--text-muted)' }}>{ODDS_LABELS[i]}</span> {pct(p)}
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="fs-label" style={{ padding: '10px 16px 12px', color: 'var(--text-faint)', margin: 0 }}>
          Clinched: in no matter what. In on points: in with any results if the points order holds. Alive: needs help.
          Percentages simulate the rest of the week from each starting lineup's projections.
        </p>
      </div>

      <div style={panel}>
        <div style={{ ...panelHeader, display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
          <label htmlFor="scenario-owner">Scenarios for</label>
          <select
            id="scenario-owner"
            value={team.owner}
            onChange={e => setSelected(e.target.value)}
            style={{ background: 'var(--bg-page)', color: 'var(--text-primary)', border: '1px solid var(--border-mid)', borderRadius: '6px', padding: '6px 10px' }}
          >
            {data.teams.map(t => <option key={t.owner} value={t.owner}>{t.owner}</option>)}
          </select>
          <span className="fs-body" style={{ color: STATUS_COLOR[team.status] }}>{team.status}</span>
        </div>
        <TeamDetail team={team} started={data.started} />
      </div>
    </div>
  )
}
