import { useState } from 'react'
import { api, errorMessage } from '../lib/api'
import { count, date, EmptyState, Icon, Modal, Notice } from '../components/ui'
import type { ApiKey, DashboardData } from '../types'

export default function Keys({
  token,
  data,
  onCreate,
  onRefresh,
}: {
  token: string
  data: DashboardData
  onCreate: () => void
  onRefresh: () => void
}) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [revoking, setRevoking] = useState<ApiKey | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const keys = [...data.keys]
    .reverse()
    .filter(
      (key) =>
        `${key.key_prefix} ${key.id}`.toLowerCase().includes(query.toLowerCase()) &&
        (filter === 'all' || (filter === 'active' ? !key.is_revoked : key.is_revoked)),
    )
  async function revoke() {
    if (!revoking) return
    setBusy(true)
    setError('')
    try {
      await api<void>(`/portal/keys/${revoking.id}`, { token, method: 'DELETE' })
      setNotice(`API key #${revoking.id} was revoked.`)
      setRevoking(null)
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      setBusy(false)
      onRefresh()
    }
  }
  return (
    <div className="page-stack">
      {notice && <Notice success>{notice}</Notice>}
      <section className="panel">
        <div className="panel-heading">
          <div>
            <h2>
              Your API keys <span className="count-badge">{data.keys.length}</span>
            </h2>
            <p>Secure access for every integration.</p>
          </div>
          <button className="button primary" onClick={onCreate}>
            <Icon name="plus" size={17} />
            Create key
          </button>
        </div>
        <div className="table-toolbar">
          <div className="search-field">
            <Icon name="search" size={18} />
            <input
              aria-label="Search API keys"
              placeholder="Search by prefix or key ID…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <select
            aria-label="Filter API keys"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="all">All keys</option>
            <option value="active">Active</option>
            <option value="revoked">Revoked</option>
          </select>
        </div>
        {keys.length ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>API key</th>
                  <th>Plan</th>
                  <th>Status</th>
                  <th>Monthly usage</th>
                  <th>Created</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {keys.map((key) => {
                  const plan = data.plans.find((p) => p.id === key.plan_id)
                  const quota = data.analytics.quota_usage.find((q) => q.api_key_id === key.id)
                  return (
                    <tr key={key.id}>
                      <td>
                        <div className="table-key">
                          <span className="key-icon">
                            <Icon name="key" size={17} />
                          </span>
                          <span>
                            <code>{key.key_prefix}…</code>
                            <small>Key #{key.id}</small>
                          </span>
                        </div>
                      </td>
                      <td>
                        <span className="badge plan">{plan?.name || `Plan #${key.plan_id}`}</span>
                      </td>
                      <td>
                        <span className={`status ${key.is_revoked ? 'inactive' : ''}`}>
                          <span className="dot" />
                          {key.is_revoked ? 'Revoked' : 'Active'}
                        </span>
                      </td>
                      <td>
                        <strong>{count(quota?.used || 0)}</strong>
                        <span className="subtle">
                          {' '}
                          / {count(quota?.limit || plan?.monthly_quota || 0)}
                        </span>
                      </td>
                      <td className="subtle">{date(key.created_at)}</td>
                      <td>
                        {!key.is_revoked && (
                          <button
                            className="text-button danger"
                            onClick={() => {
                              setRevoking(key)
                              setError('')
                            }}
                            aria-label={`Revoke key ${key.id}`}
                          >
                            Revoke
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState
            title={data.keys.length ? 'No matching keys' : 'Your first integration starts here'}
            action={
              !data.keys.length && (
                <button className="button secondary" onClick={onCreate}>
                  Create your first key
                  <Icon name="arrow" size={16} />
                </button>
              )
            }
          >
            {data.keys.length
              ? 'Try another search or status filter.'
              : 'Create a key, save it, and use it to call your APIs.'}
          </EmptyState>
        )}
        <div className="panel-note">
          <Icon name="shield" size={16} />
          Only key prefixes are shown. Full keys are available once, at creation.
        </div>
      </section>
      {revoking && (
        <Modal
          title="Revoke this API key?"
          subtitle={`Key #${revoking.id} · ${revoking.key_prefix}…`}
          onClose={() => setRevoking(null)}
          busy={busy}
        >
          {error && <Notice>{error}</Notice>}
          <p>
            Requests using this key will be rejected. Existing integrations using it will need a new
            key.
          </p>
          <div className="modal-actions">
            <button className="button secondary" disabled={busy} onClick={() => setRevoking(null)}>
              Keep key
            </button>
            <button className="button destructive" disabled={busy} onClick={revoke}>
              {busy ? 'Revoking…' : 'Revoke key'}
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
