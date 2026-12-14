/**
 * NewBadge.jsx — gold "NEW" pill, plus the switch for when Playoff Scenarios
 * is promoted. The backend turns it on for week 13 and off after week 14.
 */
import { useQuery } from '@tanstack/react-query'

export function usePlayoffSpotlight() {
  const { data } = useQuery({
    queryKey: ['playoff-spotlight'],
    queryFn: () => fetch('/api/in-season/playoff-spotlight').then(r => r.json()),
  })
  return Boolean(data?.show)
}

export default function NewBadge() {
  return (
    <span style={{ background: 'var(--gold)', color: 'var(--bg-page)', borderRadius: '4px', padding: '1px 4px', fontSize: '10px', fontWeight: 700, letterSpacing: '0.5px', verticalAlign: 'middle' }}>
      NEW
    </span>
  )
}
