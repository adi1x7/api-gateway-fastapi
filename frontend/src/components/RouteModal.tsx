import { useState, type FormEvent } from 'react'
import { api, errorMessage } from '../lib/api'
import { makeRoute, type RenameRow } from '../lib/routeForm'
import { Icon, Modal, Notice } from './ui'
import type { ApiRoute } from '../types'

export default function RouteModal({
  token,
  route,
  onClose,
  onSaved,
}: {
  token: string
  route: ApiRoute | null
  onClose: () => void
  onSaved: () => void
}) {
  const [prefix, setPrefix] = useState(route?.prefix || '')
  const [target, setTarget] = useState(route?.target_url || '')
  const [ttl, setTtl] = useState(String(route?.cache_ttl_sec || 0))
  const [active, setActive] = useState(route?.is_active ?? true)
  const [renames, setRenames] = useState<RenameRow[]>(
    Object.entries(route?.transform_rules.rename_request_fields || {}).map(([source, target]) => ({
      source,
      target,
    })),
  )
  const [mask, setMask] = useState((route?.transform_rules.mask_response_fields || []).join(', '))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  function template(value: string) {
    if (!value) return
    const billing = value === 'billing'
    setPrefix(`/v1/${value}`)
    setTarget(billing ? 'http://billing-java:8080' : 'http://catalog-python:8000')
    setTtl(billing ? '0' : '30')
    setActive(true)
    setRenames(
      billing
        ? [
            { source: 'user_id', target: 'userId' },
            { source: 'amount_inr', target: 'amountInr' },
          ]
        : [],
    )
    setMask(billing ? '' : 'internal_cost_code, supplier_secret')
    setError('')
  }
  async function submit(event: FormEvent) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      const data = makeRoute(prefix.trim(), target.trim(), ttl, active, renames, mask)
      await api<ApiRoute>(route ? `/admin/routes/${route.id}` : '/admin/routes', {
        token,
        method: route ? 'PATCH' : 'POST',
        data,
      })
      onSaved()
      onClose()
    } catch (error) {
      setError(errorMessage(error))
      onSaved()
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal
      title={route ? 'Edit API route' : 'Connect an API'}
      subtitle="Define where requests go and how payloads are transformed."
      onClose={onClose}
      busy={busy}
    >
      {error && <Notice>{error}</Notice>}
      <form className="form-stack" onSubmit={submit}>
        <fieldset disabled={busy} className="form-stack unstyled-fieldset">
          {!route && (
            <label>
              Start with a template
              <select defaultValue="" onChange={(e) => template(e.target.value)}>
                <option value="">Custom route</option>
                <option value="billing">Java billing · Docker</option>
                <option value="catalog">Python catalog · Docker</option>
              </select>
            </label>
          )}
          <label>
            Public prefix
            <input
              required
              placeholder="/v1/billing"
              value={prefix}
              maxLength={68}
              onChange={(e) => setPrefix(e.target.value)}
            />
          </label>
          <label>
            Upstream URL
            <input
              required
              type="url"
              placeholder="http://billing-java:8080"
              value={target}
              maxLength={2048}
              onChange={(e) => setTarget(e.target.value)}
            />
            <small>The gateway must be able to reach this address.</small>
          </label>
          <div className="form-columns">
            <label>
              GET cache lifetime (seconds)
              <input
                type="number"
                required
                min={0}
                max={86400}
                step={1}
                value={ttl}
                onChange={(e) => setTtl(e.target.value)}
              />
              <small>Set 0 to disable caching.</small>
            </label>
            <label className="check-label">
              <input
                type="checkbox"
                checked={active}
                onChange={(e) => setActive(e.target.checked)}
              />
              <span>
                Route enabled<small>Allow requests to this service.</small>
              </span>
            </label>
          </div>
          <div className="field-section">
            <div className="field-heading">
              <h3>Rename request fields</h3>
              <button
                type="button"
                className="text-button"
                onClick={() => setRenames([...renames, { source: '', target: '' }])}
              >
                <Icon name="plus" size={15} />
                Add field
              </button>
            </div>
            <p className="muted-text">Map incoming JSON names to the names your service expects.</p>
            {renames.map((row, index) => (
              <div className="rename-row" key={index}>
                <input
                  aria-label={`Source field ${index + 1}`}
                  placeholder="user_id"
                  value={row.source}
                  maxLength={128}
                  onChange={(e) =>
                    setRenames(
                      renames.map((item, i) =>
                        i === index ? { ...item, source: e.target.value } : item,
                      ),
                    )
                  }
                />
                <Icon name="arrow" size={16} />
                <input
                  aria-label={`Destination field ${index + 1}`}
                  placeholder="userId"
                  value={row.target}
                  maxLength={128}
                  onChange={(e) =>
                    setRenames(
                      renames.map((item, i) =>
                        i === index ? { ...item, target: e.target.value } : item,
                      ),
                    )
                  }
                />
                <button
                  className="icon-button"
                  type="button"
                  aria-label={`Remove field ${index + 1}`}
                  onClick={() => setRenames(renames.filter((_, i) => i !== index))}
                >
                  <Icon name="close" size={16} />
                </button>
              </div>
            ))}
          </div>
          <label>
            Hide response fields
            <textarea
              rows={2}
              placeholder="internal_cost_code, supplier_secret"
              value={mask}
              onChange={(e) => setMask(e.target.value)}
            />
            <small>
              Comma-separated names. Matching fields are removed from nested objects too.
            </small>
          </label>
        </fieldset>
        <div className="modal-actions">
          <button type="button" className="button secondary" disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button className="button primary" disabled={busy}>
            {busy ? 'Saving…' : route ? 'Save changes' : 'Create route'}
            <Icon name="check" size={16} />
          </button>
        </div>
      </form>
    </Modal>
  )
}
