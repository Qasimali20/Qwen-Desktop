import type { UsageStatus } from '../api/types'
import { formatTokens } from './text'

/** "1.2M of 5M tokens" / "1.2M tokens · unlimited" */
export function usageLine(u: UsageStatus): string {
  return u.limit === null ? `${formatTokens(u.used)} tokens · no limit` : `${formatTokens(u.used)} of ${formatTokens(u.limit)} tokens`
}

/** "5M", "500k", "1.5m", "2,000,000" → tokens; "" → null; NaN when unreadable. */
export function parseTokens(input: string): number | null {
  const s = input.trim().toLowerCase().replace(/[,_\s]/g, '')
  if (!s) return null
  const m = /^(\d+(?:\.\d+)?)([kmb])?$/.exec(s)
  if (!m) return Number.NaN
  const mult = { k: 1e3, m: 1e6, b: 1e9 }[m[2] as 'k' | 'm' | 'b'] ?? 1
  return Math.round(Number(m[1]) * mult)
}

