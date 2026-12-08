import { useState, type FormEvent } from 'react'
import { api, errorMessage } from '../lib/api'
import { Icon, Logo, Notice } from '../components/ui'
import type { Developer, Token } from '../types'

export default function Auth({
  onLogin,
  expired,
}: {
  onLogin: (token: string) => void
  expired: boolean
}) {
  const [register, setRegister] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [created, setCreated] = useState(false)
  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      if (register) {
        await api<Developer>('/portal/register', { method: 'POST', data: { email, password } })
        setRegister(false)
        setCreated(true)
        setPassword('')
      } else {
        const result = await api<Token>('/portal/login', {
          method: 'POST',
          data: { email, password },
        })
        onLogin(result.access_token)
      }
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }
  return (
    <main className="auth-layout">
      <section className="auth-form-side">
        <Logo />
        <div className="auth-form-container">
          <span className="eyebrow">DEVELOPER CONSOLE</span>
          <h1>{register ? 'Build something great.' : 'Welcome back.'}</h1>
          <p className="auth-intro">
            {register
              ? 'Create your account and put your APIs to work.'
              : 'Your APIs, keys, and usage. All in one place.'}
          </p>
          {expired && !created && <Notice>Your session has expired. Sign in to continue.</Notice>}
          {created && (
            <Notice success>Your account is ready. Sign in with your new password.</Notice>
          )}
          {error && <Notice>{error}</Notice>}
          <form onSubmit={submit} className="form-stack">
            <label>
              Email address
              <input
                type="email"
                name="email"
                autoComplete="username"
                placeholder="you@example.com"
                value={email}
                required
                maxLength={320}
                onChange={(e) => setEmail(e.target.value)}
                disabled={busy}
              />
            </label>
            <label>
              Password
              <div className="password-field">
                <input
                  type={show ? 'text' : 'password'}
                  name="password"
                  autoComplete={register ? 'new-password' : 'current-password'}
                  placeholder={register ? 'At least 12 characters' : 'Enter your password'}
                  value={password}
                  required
                  minLength={12}
                  maxLength={128}
                  onChange={(e) => setPassword(e.target.value)}
                  disabled={busy}
                />
                <button
                  type="button"
                  className="icon-button"
                  aria-label={show ? 'Hide password' : 'Show password'}
                  onClick={() => setShow(!show)}
                >
                  <Icon name="eye" />
                </button>
              </div>
              {register && <small>Use 12–128 characters for your password.</small>}
            </label>
            <button className="button primary full" disabled={busy}>
              {busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}
              <Icon name="arrow" size={18} />
            </button>
          </form>
          <p className="auth-switch">
            {register ? 'Already have an account?' : 'New to Gateway?'}{' '}
            <button
              type="button"
              className="text-button"
              disabled={busy}
              onClick={() => {
                setRegister(!register)
                setError('')
                setCreated(false)
                setPassword('')
              }}
            >
              {register ? 'Sign in' : 'Create an account'}
            </button>
          </p>
        </div>
        <p className="auth-footer">
          Gateway developer platform <span>Built for better integrations.</span>
        </p>
      </section>
      <aside className="auth-art">
        <div className="art-top">
          <span className="pill dark">ONE GATEWAY. MORE POSSIBILITIES.</span>
          <span className="art-orbit">✳</span>
        </div>
        <div className="network-art" aria-hidden="true">
          <div className="network-node java">
            J<span>Billing</span>
          </div>
          <div className="network-line one" />
          <div className="network-hub">
            <Icon name="layers" size={44} />
          </div>
          <div className="network-line two" />
          <div className="network-node python">
            Py<span>Catalog</span>
          </div>
          <div className="network-label">/v1/your-next-idea</div>
        </div>
        <div className="art-copy">
          <h2>
            Connect your services.
            <br />
            Control your possibilities.
          </h2>
          <p>
            A single home for secure access, reliable integrations, and a clear view of your API
            usage.
          </p>
          <div className="art-features">
            <span>
              <Icon name="shield" size={17} />
              Secure access
            </span>
            <span>
              <Icon name="activity" size={17} />
              Usage insights
            </span>
          </div>
        </div>
      </aside>
    </main>
  )
}
