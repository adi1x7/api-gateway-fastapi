import { useEffect, useState } from 'react'
import { api, errorMessage } from '../lib/api'
import { pages, currentPage } from '../lib/navigation'
import { Icon, Loading, Logo, Notice } from '../components/ui'
import KeyModal from '../components/KeyModal'
import Overview from '../pages/Overview'
import Keys from '../pages/Keys'
import Plans from '../pages/Plans'
import Routes from '../pages/Routes'
import type { Analytics, ApiKey, DashboardData, Developer, Page, Plan } from '../types'

export default function Workspace({
  token,
  user,
  onLogout,
}: {
  token: string
  user: Developer
  onLogout: () => void
}) {
  const [page, setPage] = useState<Page>(() => currentPage(user.role === 'ADMIN'))
  const [data, setData] = useState<DashboardData | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [updated, setUpdated] = useState<Date | null>(null)
  const [creating, setCreating] = useState<{ planId?: number } | null>(null)
  const [ready, setReady] = useState<boolean | null>(null)
  const refresh = () => setRevision((n) => n + 1)
  useEffect(() => {
    const changed = () => setPage(currentPage(user.role === 'ADMIN'))
    window.addEventListener('hashchange', changed)
    return () => window.removeEventListener('hashchange', changed)
  }, [user.role])
  useEffect(() => {
    const controller = new AbortController()
    setBusy(true)
    setError('')
    const options = { token, signal: controller.signal }
    Promise.all([
      api<ApiKey[]>('/portal/keys', options),
      api<Plan[]>('/portal/plans', options),
      api<Analytics>('/portal/analytics', options),
    ])
      .then(([keys, plans, analytics]) => {
        if (!controller.signal.aborted) {
          setData({ keys, plans, analytics })
          setUpdated(new Date())
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) setError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false)
      })
    api<{ status: string }>('/ready', { signal: controller.signal })
      .then(() => {
        if (!controller.signal.aborted) setReady(true)
      })
      .catch(() => {
        if (!controller.signal.aborted) setReady(false)
      })
    return () => controller.abort()
  }, [token, revision])
  const create = (planId?: number) => setCreating({ planId })
  return (
    <div className="app-shell">
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault()
          document.getElementById('main-content')?.focus()
        }}
      >
        Skip to content
      </a>
      <aside className="sidebar">
        <Logo />
        <div className="workspace-label">
          <span className="workspace-avatar">{user.email[0].toUpperCase()}</span>
          <div>
            <strong>{user.role === 'ADMIN' ? 'Admin workspace' : 'Developer workspace'}</strong>
            <small>Your API control center</small>
          </div>
        </div>
        <span className="nav-label">WORKSPACE</span>
        <nav aria-label="Main navigation">
          {(Object.keys(pages) as Page[])
            .filter((key) => key !== 'routes' || user.role === 'ADMIN')
            .map((key) => (
              <a
                key={key}
                href={`#${key}`}
                className={page === key ? 'nav-link active' : 'nav-link'}
                aria-current={page === key ? 'page' : undefined}
              >
                <Icon name={pages[key].icon} />
                {pages[key].title}
                {key === 'routes' && <span className="admin-chip">Admin</span>}
              </a>
            ))}
        </nav>
        <div className="sidebar-bottom">
          <a className="nav-link" href="/api/docs" target="_blank" rel="noreferrer">
            <Icon name="book" />
            API reference
            <Icon name="external" size={14} />
          </a>
          <div className="sidebar-tip">
            <Icon name="code" size={22} />
            <strong>One key. Your next idea.</strong>
            <p>Connect your services through a single gateway.</p>
          </div>
          <div className="account">
            <span className="avatar">{user.email.slice(0, 2).toUpperCase()}</span>
            <div>
              <strong title={user.email}>{user.email}</strong>
              <small>{user.role === 'ADMIN' ? 'Administrator' : 'Developer'}</small>
            </div>
            <button className="icon-button" aria-label="Sign out" onClick={onLogout}>
              <Icon name="logout" size={18} />
            </button>
          </div>
        </div>
      </aside>
      <div className="main-area">
        <header className="topbar">
          <div className="breadcrumb">
            Workspace <span>/</span>
            <strong>{pages[page].title}</strong>
          </div>
          <span className={`connection-status ${ready === false ? 'offline' : ''}`}>
            <span className="dot" />
            {ready === null ? 'Checking gateway' : ready ? 'Gateway ready' : 'Gateway unavailable'}
          </span>
        </header>
        <main className="content" id="main-content" tabIndex={-1}>
          <div className="page-heading">
            <div>
              <span className="eyebrow">DEVELOPER CONSOLE</span>
              <h1>{pages[page].title}</h1>
              <p>{pages[page].description}</p>
            </div>
            <div className="refresh-area">
              {updated && (
                <span>
                  Updated{' '}
                  {updated.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}
                </span>
              )}
              <button className="button secondary" disabled={busy} onClick={refresh}>
                <Icon name="refresh" size={16} />
                {busy ? 'Refreshing…' : 'Refresh'}
              </button>
            </div>
          </div>
          {error && (
            <Notice>
              {error} {data && 'Showing the last successfully loaded data.'}
            </Notice>
          )}
          {!data && busy ? (
            <Loading />
          ) : !data ? (
            <section className="panel">
              <div className="empty">
                <h2>We couldn’t load your workspace.</h2>
                <p>Check your gateway connection, then try again.</p>
                <button className="button primary" onClick={refresh}>
                  Try again
                </button>
              </div>
            </section>
          ) : (
            <>
              {page === 'overview' && <Overview data={data} onCreate={() => create()} />}
              {page === 'keys' && (
                <Keys token={token} data={data} onCreate={() => create()} onRefresh={refresh} />
              )}
              {page === 'plans' && <Plans plans={data.plans} onCreate={create} />}
              {page === 'routes' && user.role === 'ADMIN' && (
                <Routes token={token} refreshVersion={revision} />
              )}
            </>
          )}
          <footer className="workspace-footer">
            <span>Gateway · Built to connect.</span>
            <span>Usage shown for the current UTC month.</span>
          </footer>
        </main>
      </div>
      {creating && data && (
        <KeyModal
          token={token}
          plans={data.plans}
          initialPlan={creating.planId}
          onClose={() => setCreating(null)}
          onCreated={refresh}
        />
      )}
    </div>
  )
}
