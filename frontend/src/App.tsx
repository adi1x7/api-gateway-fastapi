import { useCallback, useEffect, useState } from 'react'
import { api, ApiError, errorMessage, readSession, storeSession } from './lib/api'
import Auth from './pages/Auth'
import { Loading, Logo, Notice } from './components/ui'
import Workspace from './layouts/Workspace'
import type { Developer } from './types'

export default function App() {
  const [token, setToken] = useState(readSession)
  const [user, setUser] = useState<Developer | null>(null)
  const [loading, setLoading] = useState(Boolean(token))
  const [expired, setExpired] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const logout = useCallback((wasExpired = false) => {
    storeSession('')
    setToken('')
    setUser(null)
    setExpired(wasExpired)
    setError('')
  }, [])
  useEffect(() => {
    const handler = (event: Event) => {
      if ((event as CustomEvent<string>).detail === token) logout(true)
    }
    window.addEventListener('gateway:expired', handler)
    return () => window.removeEventListener('gateway:expired', handler)
  }, [token, logout])
  useEffect(() => {
    if (!token) {
      setLoading(false)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    setError('')
    api<Developer>('/portal/me', { token, signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setUser(result)
      })
      .catch((error) => {
        if (!controller.signal.aborted && !(error instanceof ApiError && error.status === 401))
          setError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [token, revision])
  if (!token)
    return (
      <Auth
        expired={expired}
        onLogin={(value) => {
          storeSession(value)
          setExpired(false)
          setLoading(true)
          setToken(value)
        }}
      />
    )
  if (loading)
    return (
      <div className="session-screen">
        <Logo />
        <Loading label="Opening your workspace…" />
      </div>
    )
  if (error || !user)
    return (
      <div className="session-screen">
        <Logo />
        <Notice>{error || 'Could not verify your session.'}</Notice>
        <div className="button-group">
          <button className="button primary" onClick={() => setRevision((n) => n + 1)}>
            Try again
          </button>
          <button className="button secondary" onClick={() => logout()}>
            Sign out
          </button>
        </div>
      </div>
    )
  return <Workspace key={token} token={token} user={user} onLogout={() => logout()} />
}
