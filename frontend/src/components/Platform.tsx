import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Building2, Loader2, Pause, Pencil, Play, Plus, X } from 'lucide-react'
import { api } from '../api/client'
import type { Org, Plan } from '../api/types'
import { formatTokens } from '../lib/text'
import { parseTokens } from '../lib/usage'
import { useApp } from '../store/app'
import { ActivityTab } from './AdminActivity'
import { HealthTab } from './AdminHealth'
import { PlansTab } from './AdminPlans'

const planLabel = (p: Plan) => `${p.name} · ${p.monthly_tokens === null ? 'unlimited' : `${formatTokens(p.monthly_tokens)}/user/month`}`

function randomPassword(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(12))
  return btoa(String.fromCharCode(...bytes)).replace(/[+/=]/g, '').slice(0, 14)
}

/** Budget + plans fields, shared by "new organisation" and "edit organisation". */
function OrgFields({ plans, budget, setBudget, planIds, setPlanIds, defaultPlan, setDefaultPlan }: {
  plans: Plan[]; budget: string; setBudget: (v: string) => void; planIds: string[]; setPlanIds: (v: string[]) => void
  defaultPlan: string; setDefaultPlan: (v: string) => void
}) {
  const parsed = parseTokens(budget)
  return (
    <>
      <label className="limits-row">Monthly token budget for the whole organisation
        <input placeholder="e.g. 50M (blank = unlimited)" value={budget} onChange={(e) => setBudget(e.target.value)}
          className={Number.isNaN(parsed) ? 'invalid' : ''} />
        <span className="muted small">{Number.isNaN(parsed) ? 'Use a number, optionally with k, M or B.'
          : parsed === null ? 'Unlimited.' : `${parsed.toLocaleString()} tokens across all its users, reset on the 1st.`}</span>
      </label>
      <fieldset className="org-plans">
        <legend>Plans its admins can assign</legend>
        {plans.map((p) => (
          <label key={p.id} className="check">
            <input type="checkbox" checked={planIds.includes(p.id)} onChange={(e) => {
              const next = e.target.checked ? [...planIds, p.id] : planIds.filter((x) => x !== p.id)
              setPlanIds(next)
              if (!next.includes(defaultPlan)) setDefaultPlan(next[0] ?? '')
            }} /> {planLabel(p)}
          </label>
        ))}
      </fieldset>
      <label className="limits-row">Default plan for its users
        <select value={defaultPlan} onChange={(e) => setDefaultPlan(e.target.value)} disabled={!planIds.length}>
          {plans.filter((p) => planIds.includes(p.id)).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
    </>
  )
}

function OrgDialog({ org, plans, onClose }: { org: Org | null; plans: Plan[]; onClose: (changed: boolean) => void }) {
  const notify = useApp((s) => s.notify)
  const catalogueDefault = plans.find((p) => p.is_default)?.id ?? plans[0]?.id ?? ''
  const [name, setName] = useState(org?.name ?? '')
  const [budget, setBudget] = useState(org?.token_budget == null ? '' : formatTokens(org.token_budget))
  const [planIds, setPlanIds] = useState<string[]>(org?.plan_ids ?? (catalogueDefault ? [catalogueDefault] : []))
  const [defaultPlan, setDefaultPlan] = useState(org?.default_plan_id ?? catalogueDefault)
  const [admin, setAdmin] = useState({ username: '', display_name: '', password: randomPassword() })
  const [busy, setBusy] = useState(false)
  const parsed = parseTokens(budget)
  const valid = name.trim() && !Number.isNaN(parsed) && planIds.length && planIds.includes(defaultPlan)
    && (org || (admin.username.trim() && admin.password.length >= 8))

  const save = async () => {
    if (!valid) return
    setBusy(true)
    try {
      if (org) {
        await api.platform.updateOrg(org.id, { name: name.trim(), token_budget: parsed, plan_ids: planIds, default_plan_id: defaultPlan })
        notify(`Saved ${name.trim()}`)
      } else {
        await api.platform.createOrg({ name: name.trim(), token_budget: parsed, plan_ids: planIds, default_plan_id: defaultPlan,
          admin: { ...admin, username: admin.username.trim(), display_name: admin.display_name.trim() || admin.username.trim() } })
        notify(`Created ${name.trim()}. Send ${admin.username.trim()} their password securely.`)
      }
      onClose(true)
    } catch (e) { notify((e as Error).message) } finally { setBusy(false) }
  }

  return createPortal(
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose(false)}>
      <div className="modal org-dialog" role="dialog" aria-label={org ? `Edit ${org.name}` : 'New organisation'}>
        <header>
          <h2>{org ? org.name : 'New organisation'}</h2>
          <button className="icon-btn" onClick={() => onClose(false)} aria-label="Close"><X size={18} /></button>
        </header>
        <label className="limits-row">Name
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Customer company name" maxLength={120} autoFocus />
        </label>
        <OrgFields plans={plans} budget={budget} setBudget={setBudget} planIds={planIds} setPlanIds={setPlanIds}
          defaultPlan={defaultPlan} setDefaultPlan={setDefaultPlan} />
        {!org && (
          <fieldset className="org-plans">
            <legend>First administrator (manages this organisation's users)</legend>
            <div className="form-grid">
              <input placeholder="Username, e.g. name@company.com" value={admin.username}
                onChange={(e) => setAdmin({ ...admin, username: e.target.value })} />
              <input placeholder="Full name" value={admin.display_name} onChange={(e) => setAdmin({ ...admin, display_name: e.target.value })} />
              <div className="pw-row">
                <input value={admin.password} onChange={(e) => setAdmin({ ...admin, password: e.target.value })} minLength={8} />
                <button type="button" className="btn ghost sm" onClick={() => setAdmin({ ...admin, password: randomPassword() })}>Generate</button>
              </div>
            </div>
          </fieldset>
        )}
        <div className="row-end">
          <button className="btn ghost" onClick={() => onClose(false)}>Cancel</button>
          <button className="btn primary" disabled={busy || !valid} onClick={() => void save()}>
            {busy ? <Loader2 size={14} className="spin" /> : org ? 'Save' : 'Create organisation'}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

function OrgsTab() {
  const { notify, user } = useApp()
  const [orgs, setOrgs] = useState<Org[] | null>(null)
  const [plans, setPlans] = useState<Plan[]>([])
  const [editing, setEditing] = useState<Org | 'new' | null>(null)
  const load = useCallback(() => {
    void Promise.all([api.platform.orgs(), api.platform.plans()]).then(([o, p]) => { setOrgs(o); setPlans(p) })
      .catch((e) => notify((e as Error).message))
  }, [notify])
  useEffect(load, [load])
  if (!orgs) return <Loader2 className="spin" />
  const planName = (id: string | null) => plans.find((p) => p.id === id)?.name ?? '—'

  const toggle = async (o: Org) => {
    const suspend = o.status === 'active'
    if (suspend && !confirm(`Suspend ${o.name}? Its ${o.users} user(s) are signed out at once and their API keys stop working until you reactivate it. No data is deleted.`)) return
    try { await api.platform.updateOrg(o.id, { status: suspend ? 'suspended' : 'active' }); load() } catch (e) { notify((e as Error).message) }
  }

  return (
    <>
      <div className="section-head">
        <h3>{orgs.length} organisation{orgs.length === 1 ? '' : 's'}</h3>
        <button className="btn primary sm" onClick={() => setEditing('new')}><Plus size={14} /> New organisation</button>
      </div>
      <div className="table-wrap admin-table">
        <table>
          <thead><tr><th>Organisation</th><th>Status</th><th>Users</th><th>Tokens this month</th><th>Plans</th><th /></tr></thead>
          <tbody>
            {orgs.map((o) => (
              <tr key={o.id} className={o.status === 'suspended' ? 'dim' : ''}>
                <td><div className="user-cell"><span className="initials"><Building2 size={14} /></span>
                  <span><strong>{o.name}</strong><span className="muted small">{o.slug}{o.id === user?.org_id ? ' · yours' : ''}</span></span></div></td>
                <td>{o.status === 'active' ? <span className="badge ok">Active</span> : <span className="badge danger">Suspended</span>}</td>
                <td>{o.users}<span className="muted small"> · {o.admins} admin{o.admins === 1 ? '' : 's'}</span></td>
                <td className="usage-cell">
                  {o.usage.budget !== null && (
                    <div className={`usage-bar compact ${o.usage.state}`}><span style={{ width: `${Math.min(100, o.usage.percent ?? 0)}%` }} /></div>
                  )}
                  <span className={o.usage.state !== 'ok' ? `usage-${o.usage.state}` : ''}>
                    {formatTokens(o.usage.used)}{o.usage.budget === null ? ' · no budget' : ` of ${formatTokens(o.usage.budget)}`}
                  </span>
                </td>
                <td>{o.plan_ids.length}<span className="muted small"> · default {planName(o.default_plan_id)}</span></td>
                <td className="row-actions">
                  <button className="icon-btn sm" title="Edit" onClick={() => setEditing(o)}><Pencil size={14} /></button>
                  {o.id !== user?.org_id && (
                    <button className="icon-btn sm" title={o.status === 'active' ? 'Suspend' : 'Reactivate'} onClick={() => void toggle(o)}>
                      {o.status === 'active' ? <Pause size={14} /> : <Play size={14} />}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && <OrgDialog org={editing === 'new' ? null : editing} plans={plans}
        onClose={(changed) => { setEditing(null); if (changed) load() }} />}
    </>
  )
}

/** Platform console: customer organisations, the plan catalogue, server health and all activity. */
export function PlatformView() {
  const { user, navigate } = useApp()
  const [tab, setTab] = useState<'orgs' | 'plans' | 'health' | 'activity'>('orgs')
  useEffect(() => { if (user && !user.platform_admin) navigate({ name: 'home' }, true) }, [user, navigate])
  if (!user?.platform_admin) return null
  return (
    <div className="page">
      <div className="page-inner wide">
        <div className="page-head"><h1>Platform</h1></div>
        <div className="tabs">
          <button className={tab === 'orgs' ? 'on' : ''} onClick={() => setTab('orgs')}>Organisations</button>
          <button className={tab === 'plans' ? 'on' : ''} onClick={() => setTab('plans')}>Plans</button>
          <button className={tab === 'health' ? 'on' : ''} onClick={() => setTab('health')}>Health</button>
          <button className={tab === 'activity' ? 'on' : ''} onClick={() => setTab('activity')}>Activity</button>
        </div>
        {tab === 'orgs' && <OrgsTab />}
        {tab === 'plans' && <PlansTab />}
        {tab === 'health' && <HealthTab />}
        {tab === 'activity' && <ActivityTab platform />}
      </div>
    </div>
  )
}
