import { useEffect, useState } from 'react'
import { api, errorMessage } from '../lib/api'
import { EmptyState, Icon, Loading, Notice } from '../components/ui'
import RouteModal from '../components/RouteModal'
import type { ApiRoute } from '../types'

export default function Routes({
  token,
  refreshVersion,
}: {
  token: string
  refreshVersion: number
}) {
  const [routes, setRoutes] = useState<ApiRoute[]>([])
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [revision, setRevision] = useState(0)
  const [editing, setEditing] = useState<{ route: ApiRoute | null } | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    setBusy(true)
    setError('')
    api<ApiRoute[]>('/admin/routes', { token, signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setRoutes(result)
      })
      .catch((error) => {
        if (!controller.signal.aborted) setError(errorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) setBusy(false)
      })
    return () => controller.abort()
  }, [token, revision, refreshVersion])
  const filtered = routes.filter((route) =>
    `${route.prefix} ${route.target_url}`.toLowerCase().includes(query.toLowerCase()),
  )
  return (
    <div className="page-stack">
      <div className="info-note">
        <Icon name="shield" />
        <span>Administrator workspace. Route changes affect everyone using the gateway.</span>
      </div>
      {error && <Notice>{error}</Notice>}
      <section className="panel">
        <div className="panel-heading">
          <div>
            <h2>
              Connected APIs <span className="count-badge">{routes.length}</span>
            </h2>
            <p>Routing, caching, and transformations in one place.</p>
          </div>
          <div className="button-group">
            <button
              className="icon-button bordered"
              aria-label="Refresh routes"
              disabled={busy}
              onClick={() => setRevision((n) => n + 1)}
            >
              <Icon name="refresh" size={17} />
            </button>
            <button className="button primary" onClick={() => setEditing({ route: null })}>
              <Icon name="plus" size={17} />
              Connect API
            </button>
          </div>
        </div>
        <div className="table-toolbar">
          <div className="search-field">
            <Icon name="search" size={18} />
            <input
              aria-label="Search routes"
              placeholder="Search routes or upstreams…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <span className="muted-text">
            {routes.filter((route) => route.is_active).length} enabled
          </span>
        </div>
        {busy && !routes.length ? (
          <Loading label="Loading routes…" />
        ) : filtered.length ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Route</th>
                  <th>Upstream</th>
                  <th>Status</th>
                  <th>GET cache</th>
                  <th>Transforms</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((route) => (
                  <tr key={route.id}>
                    <td>
                      <code className="route-prefix">{route.prefix}</code>
                      <small className="cell-sub">Route #{route.id}</small>
                    </td>
                    <td>
                      <span className="upstream-url" title={route.target_url}>
                        {route.target_url}
                      </span>
                    </td>
                    <td>
                      <span className={`status ${route.is_active ? '' : 'inactive'}`}>
                        <span className="dot" />
                        {route.is_active ? 'Enabled' : 'Disabled'}
                      </span>
                    </td>
                    <td>
                      {route.cache_ttl_sec ? (
                        `${route.cache_ttl_sec}s`
                      ) : (
                        <span className="subtle">Off</span>
                      )}
                    </td>
                    <td>
                      <span className="transform-count">
                        {Object.keys(route.transform_rules.rename_request_fields).length} renamed
                        <br />
                        {route.transform_rules.mask_response_fields.length} hidden
                      </span>
                    </td>
                    <td>
                      <button
                        className="text-button"
                        onClick={() => setEditing({ route })}
                        aria-label={`Edit ${route.prefix}`}
                      >
                        Edit
                        <Icon name="arrow" size={15} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          !error && (
            <EmptyState title={query ? 'No matching routes' : 'Connect your first service'}>
              {query
                ? 'Try searching for a different prefix or address.'
                : 'Add an upstream URL and give it a public gateway prefix.'}
            </EmptyState>
          )
        )}
        <div className="panel-note">
          Enabled is a route setting, not a live upstream health indicator. Disabling a route stops
          request forwarding.
        </div>
      </section>
      {editing && (
        <RouteModal
          token={token}
          route={editing.route}
          onClose={() => setEditing(null)}
          onSaved={() => setRevision((n) => n + 1)}
        />
      )}
    </div>
  )
}
