import { useEffect, useState, type FormEvent } from 'react'
import { Loader2 } from 'lucide-react'
import { api } from '../api/client'
import type { LinkInfo } from '../api/types'
import { useApp } from '../store/app'
import { LogoMark } from './LogoMark'

/** /join/<token> and /reset/<token>: open an invitation or a password-reset link and choose a password. */
export function AcceptLink({ token }: { token: string }) {
  const adoptSession = useApp((s) => s.adoptSession)
  const signedIn = useApp((s) => s.user)
  const [info, setInfo] = useState<LinkInfo | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [username, setUsername] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.invites.view(token).then((i) => { setInfo(i); setName(i.display_name ?? '') })
      .catch((e) => setError((e as Error).message))
  }, [token])

  const mismatch = confirm.length > 0 && confirm !== password
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!info || mismatch || password.length < 8) return
    setBusy(true); setError(null)
    try {
      const user = await api.invites.accept(token, info.kind === 'invite'
        ? { username: username.trim(), display_name: name.trim() || undefined, password } : { password })
      history.replaceState(null, '', '/')
      await adoptSession(user)
    } catch (err) {
      setError((err as Error).message)
    } finally { setBusy(false) }
  }

  return (
    <div className="login">
      <form className="login-card" onSubmit={submit}>
        <div className="login-brand">
          <LogoMark />
          <span className="brand-text">
            <span className="brand-name">Qwen Desktop</span>
            <span className="brand-kicker">Sovereign AI Workspace</span>
          </span>
        </div>
        {!info && !error && <Loader2 className="spin" />}
        {!info && error && <p className="form-error">{error}</p>}
        {info && (
          <>
            <h1>{info.kind === 'invite' ? `Join ${info.org_name}` : 'Choose a new password'}</h1>
            <p className="muted small">
              {info.kind === 'invite'
                ? `You've been invited${info.role === 'admin' ? ' as an administrator' : ''}. Choose a username and a password to create your account.`
                : <>For <strong>{info.username}</strong> at {info.org_name}. You'll be signed out on your other devices.</>}
            </p>
            {signedIn && <p className="muted small">You're signed in as {signedIn.username} in this browser; continuing switches to the new account.</p>}
            {info.kind === 'invite' && (
              <>
                <label className="field">
                  <span>Username</span>
                  <input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)}
                    placeholder="e.g. your work email" pattern="[A-Za-z0-9._@+\-]{2,64}" required autoFocus />
                </label>
                <label className="field">
                  <span>Full name</span>
                  <input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
                </label>
              </>
            )}
            {info.kind === 'reset' && <input type="text" autoComplete="username" value={info.username ?? ''} hidden readOnly />}
            <label className="field">
                  <span>Password</span>
              <input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)}
                minLength={8} required autoFocus={info.kind === 'reset'} />
            </label>
            <label className="field">
                  <span>Confirm password</span>
              <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)}
                className={mismatch ? 'invalid' : ''} required />
            </label>
            {mismatch && <p className="form-error">The passwords don't match.</p>}
            {error && <p className="form-error">{error}</p>}
            <button className="btn primary block" disabled={busy || mismatch || password.length < 8}>
              {busy ? <Loader2 size={16} className="spin" /> : info.kind === 'invite' ? 'Create account' : 'Set password'}
            </button>
          </>
        )}
      </form>
    </div>
  )
}
