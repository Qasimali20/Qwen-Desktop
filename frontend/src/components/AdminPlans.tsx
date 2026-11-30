import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Loader2, Pencil, Plus, Star, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { AdminUser, Org, Plan } from '../api/types'
import { formatTokens, shortDate } from '../lib/text'
import { useApp } from '../store/app'
import { parseTokens, usageLine } from '../lib/usage'
import { UsageBar } from './UsageMeter'

const planLimit = (p: Plan | undefined) => (!p ? '—' : p.monthly_tokens === null ? 'Unlimited' : `${formatTokens(p.monthly_tokens)} / month`)

// ---------------------------------------------------------------- plans tab
function PlanForm({ plan, onDone }: { plan?: Plan; onDone: () => void }) {
  const notify = useApp((s) => s.notify)
  const [name, setName] = useState(plan?.name ?? '')
  const [tokens, setTokens] = useState(plan?.monthly_tokens == null ? '' : formatTokens(plan.monthly_tokens))
  const [description, setDescription] = useState(plan?.description ?? '')
  const [isDefault, setIsDefault] = useState(!!plan?.is_default)
  const [busy, setBusy] = useState(false)
  const parsed = parseTokens(tokens)
  const invalid = Number.isNaN(parsed)
  return (
    <form className="card form" onSubmit={async (e) => {
      e.preventDefault()
      if (invalid) return
      setBusy(true)
      try {
        const body = { name: name.trim(), description: description.trim(), monthly_tokens: parsed, is_default: isDefault }
        if (plan) await api.platform.updatePlan(plan.id, body)
        else await api.platform.createPlan(body)
        onDone()
      } catch (err) { notify((err as Error).message) } finally { setBusy(false) }
    }}>
      <div className="form-grid">
        <input placeholder="Plan name (e.g. Pro)" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} required autoFocus />
        <input placeholder="Monthly tokens, e.g. 5M (blank = unlimited)" value={tokens} onChange={(e) => setTokens(e.target.value)}
          aria-invalid={invalid} className={invalid ? 'invalid' : ''} />
        <input placeholder="Description (optional)" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={300} />
        <label className="check"><input type="checkbox" checked={isDefault} disabled={!!plan?.is_default}
          onChange={(e) => setIsDefault(e.target.checked)} /> Default for new organisations</label>
      </div>
      <p className="muted small">{invalid ? 'Use a number, optionally with k, M or B (e.g. 500k, 5M).'
        : parsed === null ? 'Unlimited: no monthly cap.' : `${parsed.toLocaleString()} tokens per user per month.`}</p>
      <div className="row-end">
        <button type="button" className="btn ghost" onClick={onDone}>Cancel</button>
        <button className="btn primary" disabled={busy || invalid || !name.trim()}>
          {busy ? <Loader2 size={14} className="spin" /> : plan ? 'Save plan' : 'Create plan'}
        </button>
      </div>
    </form>
  )
}

/** Platform console: the plan catalogue. */
export function PlansTab() {
  const notify = useApp((s) => s.notify)
  const [plans, setPlans] = useState<Plan[] | null>(null)
  const [editing, setEditing] = useState<Plan | 'new' | null>(null)
  const load = useCallback(() => { void api.platform.plans().then(setPlans).catch((e) => notify((e as Error).message)) }, [notify])
  useEffect(load, [load])
  if (!plans) return <Loader2 className="spin" />
  return (
    <>
      <div className="section-head">
        <h3>Plans</h3>
        {!editing && <button className="btn primary sm" onClick={() => setEditing('new')}><Plus size={14} /> New plan</button>}
      </div>
      <p className="muted small plans-intro">
        The plan catalogue. Each organisation is allowed some of these plans and picks its default; its admins assign them
        to their users. A plan is a monthly token allowance per user (input + output, chat and API), reset on the 1st.
      </p>
      {editing && <PlanForm plan={editing === 'new' ? undefined : editing} onDone={() => { setEditing(null); load() }} />}
      <div className="table-wrap admin-table">
        <table>
          <thead><tr><th>Plan</th><th>Monthly tokens</th><th>Organisations</th><th>Users</th><th /></tr></thead>
          <tbody>
            {plans.map((p) => (
              <tr key={p.id}>
                <td><strong>{p.name}</strong>{!!p.is_default && <span className="badge accent plan-default"><Star size={11} /> Default</span>}
                  {p.description && <div className="muted small">{p.description}</div>}</td>
                <td>{planLimit(p)}</td>
                <td>{p.orgs ?? 0}</td>
                <td>{p.users}</td>
                <td className="row-actions">
                  <button className="icon-btn sm" title="Edit plan" onClick={() => setEditing(p)}><Pencil size={14} /></button>
                  {!p.is_default && (
                    <button className="icon-btn sm danger" title="Delete plan" onClick={async () => {
                      if (!confirm(`Delete the ${p.name} plan? Its ${p.users} user(s) move to their organisation's default plan.`)) return
                      try { await api.platform.deletePlan(p.id); load() } catch (e) { notify((e as Error).message) }
                    }}><Trash2 size={14} /></button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

// ---------------------------------------------------------------- per-user limits
type LimitMode = 'plan' | 'custom' | 'unlimited'

export function LimitsDialog({ user, onClose }: { user: AdminUser; onClose: (changed: boolean) => void }) {
  const notify = useApp((s) => s.notify)
  const [plans, setPlans] = useState<Plan[]>([])
  const [planId, setPlanId] = useState(user.plan_id ?? '')
  const [mode, setMode] = useState<LimitMode>(user.token_limit === null ? 'plan' : user.token_limit === -1 ? 'unlimited' : 'custom')
  const [custom, setCustom] = useState(user.token_limit && user.token_limit > 0 ? formatTokens(user.token_limit) : '')
  const [grant, setGrant] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState(user.usage)
  const [changed, setChanged] = useState(false)
  useEffect(() => { void api.admin.plans().then(setPlans) }, [])
  const def = plans.find((p) => p.org_default)
  const chosen = plans.find((p) => p.id === planId) ?? def
  const customTokens = parseTokens(custom)
  const grantTokens = parseTokens(grant)
  const close = () => onClose(changed)

  const save = async () => {
    if (mode === 'custom' && (customTokens === null || Number.isNaN(customTokens))) return
    setBusy(true)
    try {
      setStatus(await api.admin.setLimits(user.id, {
        plan_id: planId || null, token_limit: mode === 'plan' ? null : mode === 'unlimited' ? -1 : customTokens,
      }))
      setChanged(true)
      notify(`Saved ${user.display_name}'s limit`)
    } catch (e) { notify((e as Error).message) } finally { setBusy(false) }
  }
  const addTokens = async () => {
    if (!grantTokens || Number.isNaN(grantTokens)) return
    setBusy(true)
    try {
      setStatus(await api.admin.grantTokens(user.id, grantTokens, note))
      setChanged(true); setGrant(''); setNote('')
      notify(`Added ${formatTokens(grantTokens)} tokens for this month`)
    } catch (e) { notify((e as Error).message) } finally { setBusy(false) }
  }

  return createPortal(
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && close()}>
      <div className="modal limits-dialog" role="dialog" aria-label={`Token limit for ${user.display_name}`}>
        <header>
          <h2>Token limit · {user.display_name}</h2>
          <button className="icon-btn" onClick={close} aria-label="Close"><X size={18} /></button>
        </header>
        <div className="limits-status">
          <UsageBar u={status} />
          <span>{usageLine(status)} this month{status.granted ? ` (incl. ${formatTokens(status.granted)} added)` : ''} · resets {shortDate(status.period_end)}</span>
        </div>

        <h3 className="limits-h">Monthly limit</h3>
        <label className="limits-row">Plan
          <select value={planId} onChange={(e) => setPlanId(e.target.value)}>
            <option value="">Default{def ? ` (${def.name})` : ''}</option>
            {plans.map((p) => <option key={p.id} value={p.id}>{p.name} · {planLimit(p)}</option>)}
          </select>
        </label>
        <div className="limits-modes" role="radiogroup" aria-label="Limit">
          <label><input type="radio" checked={mode === 'plan'} onChange={() => setMode('plan')} /> Use the plan's limit ({planLimit(chosen)})</label>
          <label><input type="radio" checked={mode === 'custom'} onChange={() => setMode('custom')} /> Personal limit
            <input className={mode === 'custom' && Number.isNaN(customTokens) ? 'invalid' : ''} placeholder="e.g. 10M" value={custom}
              onFocus={() => setMode('custom')} onChange={(e) => setCustom(e.target.value)} /> per month</label>
          <label><input type="radio" checked={mode === 'unlimited'} onChange={() => setMode('unlimited')} /> Unlimited</label>
        </div>
        <div className="row-end">
          <button className="btn primary sm" disabled={busy || (mode === 'custom' && (customTokens === null || Number.isNaN(customTokens)))}
            onClick={() => void save()}>{busy ? <Loader2 size={14} className="spin" /> : 'Save limit'}</button>
        </div>

        <h3 className="limits-h">Add tokens for this month</h3>
        <p className="muted small">On top of the limit, until {shortDate(status.period_end)}. Useful when someone runs out before the reset.</p>
        <div className="limits-grant">
          <input placeholder="Amount, e.g. 1M" value={grant} onChange={(e) => setGrant(e.target.value)}
            className={Number.isNaN(grantTokens) ? 'invalid' : ''} />
          <input placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} />
          <button className="btn sm" disabled={busy || !grantTokens || Number.isNaN(grantTokens)} onClick={() => void addTokens()}>Add</button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

/** Organisation admins: this month's organisation budget and the plans they can assign (set by the platform). */
export function OrgTab() {
  const { user, notify } = useApp()
  const [plans, setPlans] = useState<Plan[] | null>(null)
  const [org, setOrg] = useState<Org['usage'] | null>(null)
  useEffect(() => {
    void Promise.all([api.admin.plans(), api.admin.usage(30)]).then(([p, u]) => { setPlans(p); setOrg(u.org) })
      .catch((e) => notify((e as Error).message))
  }, [notify])
  if (!plans || !org) return <Loader2 className="spin" />
  return (
    <>
      <div className="section-head"><h3>{user?.org?.name ?? 'Organisation'}</h3></div>
      <div className="card org-budget">
        <h4 className="card-title">Token budget this month</h4>
        {org.budget !== null && <div className={`usage-bar ${org.state}`}><span style={{ width: `${Math.min(100, org.percent ?? 0)}%` }} /></div>}
        <p className={org.state !== 'ok' ? `usage-${org.state}` : ''}>
          {formatTokens(org.used)} used{org.budget === null ? ' · no organisation-wide limit' : ` of ${formatTokens(org.budget)}`}
          {org.budget !== null && <> · resets {shortDate(org.period_end)}</>}
        </p>
        <p className="muted small">The budget covers everyone in the organisation (chat, API and IDE use). When it runs out, nobody here
          can send until it resets, whatever their personal limit. To change it, contact your platform provider.</p>
      </div>
      <div className="section-head"><h3>Plans you can assign</h3></div>
      <div className="table-wrap admin-table">
        <table>
          <thead><tr><th>Plan</th><th>Monthly tokens per user</th><th>Users</th></tr></thead>
          <tbody>
            {plans.map((p) => (
              <tr key={p.id}>
                <td><strong>{p.name}</strong>{!!p.org_default && <span className="badge accent plan-default"><Star size={11} /> Default</span>}
                  {p.description && <div className="muted small">{p.description}</div>}</td>
                <td>{planLimit(p)}</td>
                <td>{p.users}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">Assign plans, personal limits and extra tokens to people from the Users tab (gauge button).</p>
    </>
  )
}
