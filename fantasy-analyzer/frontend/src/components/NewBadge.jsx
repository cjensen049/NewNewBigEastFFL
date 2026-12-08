/**
 * NewBadge.jsx — small gold "NEW" pill for a recently added feature.
 *
 * Playoff Scenarios is the only one right now. The badge and the highlight that
 * goes with it switch themselves off after the 2026 season.
 */
export const IS_NEW = new Date() < new Date('2027-01-15')

export default function NewBadge() {
  if (!IS_NEW) return null
  return (
    <span style={{ background: 'var(--gold)', color: 'var(--bg-page)', borderRadius: '4px', padding: '1px 6px', fontSize: '10px', fontWeight: 700, letterSpacing: '1px', verticalAlign: 'middle' }}>
      NEW
    </span>
  )
}
