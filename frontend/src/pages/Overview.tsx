import { CopyButton, count, EmptyState, Icon, monthLabel } from '../components/ui'
import type { DashboardData } from '../types'

export default function Overview({
  data,
  onCreate,
}: {
  data: DashboardData
  onCreate: () => void
}) {
  const { analytics, keys, plans } = data
  const active = keys.filter((key) => !key.is_revoked).length
  const example = `curl "${window.location.origin}/api/v1/catalog/items" -H "X-API-Key: YOUR_API_KEY"`
  const metrics = [
    {
      label: 'Total requests',
      value: count(analytics.request_count),
      unit: '',
      icon: 'activity',
      caption: 'Logged this month',
    },
    {
      label: 'Average latency',
      value: analytics.avg_latency_ms.toFixed(1),
      unit: 'ms',
      icon: 'clock',
      caption: 'Gateway processing time',
    },
    {
      label: 'Error rate',
      value: (analytics.error_rate * 100).toFixed(1),
      unit: '%',
      icon: 'shield',
      caption: 'Responses with status 400+',
    },
    {
      label: 'Active API keys',
      value: count(active),
      unit: '',
      icon: 'key',
      caption: `${keys.length - active} revoked ${keys.length - active === 1 ? 'key' : 'keys'}`,
    },
  ]
  return (
    <div className="page-stack">
      <section className="welcome-card">
        <div>
          <span className="eyebrow">YOUR WORKSPACE</span>
          <h2>Great APIs start with a clear view.</h2>
          <p>Manage your access and keep an eye on what you’re building.</p>
          <button className="button primary" onClick={onCreate}>
            <Icon name="plus" size={17} />
            Create API key
          </button>
        </div>
        <div className="welcome-art" aria-hidden="true">
          <span className="welcome-ring" />
          <span className="welcome-square">
            <Icon name="layers" size={42} />
          </span>
          <span className="float-code">{'{ }'}</span>
        </div>
      </section>
      <div className="section-heading">
        <h2>At a glance</h2>
        <span className="pill">
          <span className="dot purple" />
          {monthLabel(analytics.month)} · UTC
        </span>
      </div>
      <div className="metric-grid">
        {metrics.map((metric) => (
          <article className="metric-card" key={metric.label}>
            <div className="metric-label">
              {metric.label}
              <span className="metric-icon">
                <Icon name={metric.icon} size={18} />
              </span>
            </div>
            <div className="metric-value">
              {metric.value}
              <small>{metric.unit}</small>
            </div>
            <p>{metric.caption}</p>
          </article>
        ))}
      </div>
      <div className="overview-grid">
        <section className="panel">
          <div className="panel-heading">
            <div>
              <h2>Monthly quota</h2>
              <p>Usage across your API keys</p>
            </div>
            <Icon name="activity" />
          </div>
          {analytics.quota_usage.length === 0 ? (
            <EmptyState title="A fresh start">Create an API key to see your usage here.</EmptyState>
          ) : (
            <div className="quota-list">
              {analytics.quota_usage.map((usage) => {
                const key = keys.find((key) => key.id === usage.api_key_id)
                const plan = plans.find((plan) => plan.id === usage.plan_id)
                const percent = Math.min(100, Math.max(0, (usage.used / usage.limit) * 100))
                return (
                  <div className="quota-row" key={usage.api_key_id}>
                    <div className="quota-title">
                      <span>
                        <code>{key?.key_prefix || 'API key'}…</code>
                        <small>#{usage.api_key_id}</small>
                      </span>
                      <span className={`badge ${usage.is_revoked ? 'muted' : ''}`}>
                        {usage.is_revoked ? 'Revoked' : plan?.name || 'Plan'}
                      </span>
                    </div>
                    <div
                      className="progress"
                      role="progressbar"
                      aria-label={`Monthly usage for API key ${usage.api_key_id}`}
                      aria-valuemin={0}
                      aria-valuemax={usage.limit}
                      aria-valuenow={Math.min(usage.used, usage.limit)}
                    >
                      <span
                        className={percent >= 90 ? 'warning-bar' : ''}
                        style={{ width: `${percent}%` }}
                      />
                    </div>
                    <div className="quota-detail">
                      <span>
                        <strong>{count(usage.used)}</strong> / {count(usage.limit)} requests
                      </span>
                      <span>{count(usage.remaining)} left</span>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
          <div className="panel-note">
            Quota includes admitted calls, cache hits, and retries. Request logs can arrive slightly
            later.
          </div>
        </section>
        <section className="panel getting-started">
          <span className="square-icon">
            <Icon name="code" size={24} />
          </span>
          <h2>Your next API call</h2>
          <p>Use your key to explore the catalog through the gateway.</p>
          <div className="code-block">
            <div className="code-heading">
              <span>TERMINAL</span>
              <CopyButton value={example} />
            </div>
            <pre>{example}</pre>
          </div>
          <div className="tip">
            <Icon name="shield" size={18} />
            <span>
              Replace YOUR_API_KEY with a key you saved. Your full key is only shown when you create
              it.
            </span>
          </div>
          <a className="text-link" href="/api/docs" target="_blank" rel="noreferrer">
            Explore API documentation
            <Icon name="external" size={15} />
          </a>
        </section>
      </div>
    </div>
  )
}
