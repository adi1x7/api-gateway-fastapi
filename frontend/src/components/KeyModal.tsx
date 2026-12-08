import { useState, type FormEvent } from 'react'
import { api, errorMessage } from '../lib/api'
import { CopyButton, count, Icon, Modal, Notice } from './ui'
import type { CreatedKey, Plan } from '../types'

export default function KeyModal({
  token,
  plans,
  initialPlan,
  onClose,
  onCreated,
}: {
  token: string
  plans: Plan[]
  initialPlan?: number
  onClose: () => void
  onCreated: () => void
}) {
  const [planId, setPlanId] = useState(
    initialPlan || plans.find((p) => p.name === 'FREE')?.id || plans[0]?.id,
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [created, setCreated] = useState<CreatedKey | null>(null)
  const plan = plans.find((p) => p.id === planId)
  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      setCreated(
        await api<CreatedKey>('/portal/keys', { token, method: 'POST', data: { plan_id: planId } }),
      )
      onCreated()
    } catch (error) {
      setError(errorMessage(error))
      onCreated()
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal
      title={created ? 'Your key is ready.' : 'Create an API key'}
      subtitle={
        created
          ? 'Copy it now. You won’t be able to view the full key again.'
          : 'Choose a plan for this key. Each key has its own usage limits.'
      }
      busy={busy}
      onClose={onClose}
    >
      {error && <Notice>{error}</Notice>}
      {created ? (
        <div className="form-stack">
          <div className="key-success">
            <span>
              <Icon name="check" size={26} />
            </span>
            <strong>{plan?.name} key created</strong>
            <small>Key #{created.id}</small>
          </div>
          <label>
            Your API key
            <input
              className="mono key-value"
              aria-label="Your API key"
              value={created.api_key}
              readOnly
              onFocus={(event) => event.currentTarget.select()}
            />
          </label>
          <CopyButton value={created.api_key} label="Copy API key" />
          <p className="muted-text">
            Keep it somewhere private. You can revoke this key from your dashboard at any time.
          </p>
          <div className="modal-actions">
            <button className="button primary" onClick={onClose}>
              I’ve saved my key
              <Icon name="check" size={16} />
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} className="form-stack">
          <label>
            Subscription plan
            <select
              value={planId}
              onChange={(e) => setPlanId(Number(e.target.value))}
              disabled={busy}
              required
            >
              {plans.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          {plan && (
            <div className="plan-summary">
              <span>
                <strong>{count(plan.rate_limit_per_min)}</strong> requests / minute
              </span>
              <span>
                <strong>{count(plan.monthly_quota)}</strong> requests / month
              </span>
            </div>
          )}
          <p className="muted-text">
            Plans in this demo do not require payment. Creating a key does not change existing keys.
          </p>
          <div className="modal-actions">
            <button className="button secondary" type="button" disabled={busy} onClick={onClose}>
              Cancel
            </button>
            <button className="button primary" disabled={busy || !planId}>
              {busy ? 'Creating…' : 'Create key'}
              <Icon name="key" size={16} />
            </button>
          </div>
        </form>
      )}
    </Modal>
  )
}
