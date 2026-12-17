/**
 * NewBadge.jsx — gold "NEW" pill, plus the switch for when Playoff Scenarios
 * is promoted. The backend turns it on for week 13 and off after week 14.
 */
import { useQuery } from '@tanstack/react-query'

// Master switch for the Playoff Scenarios page: its menu entries and every link to it.
// Off since December 2026; set to true around week 12 next season.
export const SHOW_PLAYOFF_SCENARIOS = false

export function usePlayoffSpotlight() {
  const { data } = useQuery({
    queryKey: ['playoff-spotlight'],
    queryFn: () => fetch('/api/in-season/playoff-spotlight').then(r => r.json()),
  })
  return SHOW_PLAYOFF_SCENARIOS && Boolean(data?.show)
}

export default function NewBadge() {
  return (
    <span style={{ background: 'var(--gold)', color: 'var(--bg-page)', borderRadius: '4px', padding: '1px 4px', fontSize: '10px', fontWeight: 700, letterSpacing: '0.5px', verticalAlign: 'middle' }}>
      NEW
    </span>
  )
}
