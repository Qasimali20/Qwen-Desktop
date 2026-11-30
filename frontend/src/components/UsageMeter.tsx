import { AlertTriangle, Gauge } from 'lucide-react'
import type { UsageStatus } from '../api/types'
import { formatTokens, shortDate } from '../lib/text'
import { usageLine } from '../lib/usage'
import { useApp } from '../store/app'

/** Progress bar of this month's tokens (user menu, admin user list). */
export function UsageBar({ u, compact = false }: { u: UsageStatus; compact?: boolean }) {
  const pct = u.limit === null ? 0 : Math.min(100, u.percent ?? 0)
  return (
    <div className={`usage-bar ${u.state}${compact ? ' compact' : ''}`} role="meter" aria-valuemin={0}
      aria-valuemax={u.limit ?? undefined} aria-valuenow={u.used} aria-label="Tokens used this month">
      <span style={{ width: `${u.limit === null ? 0 : Math.max(pct, u.used ? 2 : 0)}%` }} />
    </div>
  )
}

/** Section at the top of the user menu. */
export function UsageMenuSection() {
  const u = useApp((s) => s.usage)
  if (!u) return null
  return (
    <div className="usage-menu">
      <div className="usage-menu-head"><Gauge size={13} /> This month{u.plan ? ` · ${u.plan.name}` : ''}</div>
      {u.limit !== null && <UsageBar u={u} />}
      <div className="usage-menu-text">
        {usageLine(u)}
        {u.limit !== null && <> · resets {shortDate(u.period_end)}</>}
      </div>
      {u.org && u.org.budget !== null && (
        <div className={`usage-menu-text${u.org.state !== 'ok' ? ` usage-${u.org.state}` : ''}`}>
          {u.org.name}: {formatTokens(u.org.used)} of {formatTokens(u.org.budget)}
        </div>
      )}
    </div>
  )
}

/** Banner above the composer from 80% of the monthly limit; at 100% it explains why sending is off. */
export function UsageNotice() {
  const u = useApp((s) => s.usage)
  if (!u || u.state === 'ok') return null
  const reset = shortDate(u.period_end)
  // Warn about whichever budget is closer to running out: the user's own or the organisation's.
  const orgWarn = u.org?.state === 'warn' && (u.limit === null || (u.org.percent ?? 0) > (u.percent ?? 0))
  return (
    <div className={`usage-notice ${u.state}`} role="status">
      <AlertTriangle size={14} />
      <span>
        {u.blocked_by === 'org'
          ? <>Your organisation has used its monthly budget. Sending is paused for everyone until {reset}.</>
          : u.state === 'blocked'
            ? <>You've used this month's {formatTokens(u.limit ?? 0)} tokens. Sending is paused until {reset}, or until an admin adds tokens.</>
            : orgWarn
              ? <>Your organisation has used {Math.floor(u.org?.percent ?? 0)}% of its monthly budget. Resets {reset}.</>
              : <>You've used {Math.floor(u.percent ?? 0)}% of this month's tokens ({usageLine(u)}). Resets {reset}.</>}
      </span>
    </div>
  )
}
