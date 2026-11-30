import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, Copy, Link2, Loader2, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { Invite } from '../api/types'
import { shortDate, timeAgo } from '../lib/text'
import { useApp } from '../store/app'

const linkFor = (inv: Invite) => `${location.origin}/${inv.kind === 'invite' ? 'join' : 'reset'}/${inv.token}`

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return createPortal(
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal link-dialog" role="dialog" aria-label={title}>
        <header><h2>{title}</h2><button className="icon-btn" onClick={onClose} aria-label="Close"><X size={18} /></button></header>
        {children}
      </div>
    </div>,
    document.body,
  )
}

/** Shows a freshly created one-time link (the only time it is visible) with a copy button. */
export function LinkResult({ inv, who, onClose }: { inv: Invite; who: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false)
  const url = linkFor(inv)
  const copy = async () => {
    try { await navigator.clipboard.writeText(url); setCopied(true) } catch { /* insecure context: select instead */ }
    ;(document.getElementById('one-time-link') as HTMLInputElement | null)?.select()
  }
  return (
    <Modal title={inv.kind === 'invite' ? 'Invitation link' : 'Password reset link'} onClose={onClose}>
      <p className="muted small">
        Send this link to {who} over a channel you trust (Teams, WhatsApp, email). It works once and expires{' '}
        {inv.kind === 'invite' ? `on ${shortDate(inv.expires_at)}` : 'in 24 hours'}.
        {inv.kind === 'reset' && ' They choose their own password and are signed out everywhere else.'}
        {' '}It won't be shown again.
      </p>
      <div className="link-row">
        <input id="one-time-link" readOnly value={url} onFocus={(e) => e.target.select()} />
        <button className="btn primary sm" onClick={() => void copy()}>{copied ? <><Check size={14} /> Copied</> : <><Copy size={14} /> Copy</>}</button>
      </div>
      <div className="row-end"><button className="btn ghost" onClick={onClose}>Done</button></div>
    </Modal>
  )
}

export function InviteDialog({ onClose }: { onClose: (created: boolean) => void }) {
  const notify = useApp((s) => s.notify)
  const [role, setRole] = useState<'user' | 'admin'>('user')
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState<Invite | null>(null)
  if (created) return <LinkResult inv={created} who={name.trim() || 'the person'} onClose={() => onClose(true)} />
  return (
    <Modal title="Invite someone" onClose={() => onClose(false)}>
      <p className="muted small">Creates a link that lets one person join your organisation and choose their own username and password.</p>
      <label className="limits-row">Their name (optional)
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} placeholder="Pre-fills their profile" autoFocus />
      </label>
      <label className="limits-row">Role
        <select value={role} onChange={(e) => setRole(e.target.value as 'user' | 'admin')}>
          <option value="user">Member</option>
          <option value="admin">Administrator (manages users, limits and team content)</option>
        </select>
      </label>
      <label className="limits-row">Note for your team (optional)
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} placeholder="e.g. new analyst, finance" />
      </label>
      <div className="row-end">
        <button className="btn ghost" onClick={() => onClose(false)}>Cancel</button>
        <button className="btn primary" disabled={busy} onClick={async () => {
          setBusy(true)
          try { setCreated(await api.admin.createInvite({ role, display_name: name.trim() || undefined, note: note.trim() })) }
          catch (e) { notify((e as Error).message) } finally { setBusy(false) }
        }}>{busy ? <Loader2 size={14} className="spin" /> : <><Link2 size={14} /> Create link</>}</button>
      </div>
    </Modal>
  )
}

/** Pending invitations under the user list. */
export function PendingInvites({ version }: { version: number }) {
  const notify = useApp((s) => s.notify)
  const [items, setItems] = useState<Invite[]>([])
  const load = useCallback(() => { void api.admin.invites().then(setItems).catch(() => setItems([])) }, [])
  useEffect(load, [load, version])
  if (!items.length) return null
  return (
    <>
      <div className="section-head"><h3>Pending invitations</h3></div>
      <div className="table-wrap admin-table">
        <table>
          <thead><tr><th>For</th><th>Role</th><th>Created</th><th>Expires</th><th /></tr></thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.id}>
                <td><strong>{i.display_name ?? 'New member'}</strong>{i.note && <div className="muted small">{i.note}</div>}</td>
                <td>{i.role === 'admin' ? 'Administrator' : 'Member'}</td>
                <td className="muted">{timeAgo(i.created_at)}{i.created_by_name ? ` by ${i.created_by_name}` : ''}</td>
                <td className="muted">{shortDate(i.expires_at)}</td>
                <td className="row-actions">
                  <button className="icon-btn sm danger" title="Revoke invitation" onClick={async () => {
                    if (!confirm('Revoke this invitation? The link stops working.')) return
                    try { await api.admin.revokeInvite(i.id); load() } catch (e) { notify((e as Error).message) }
                  }}><Trash2 size={14} /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
