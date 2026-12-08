import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import App from '../App'
import Auth from '../pages/Auth'
import Keys from '../pages/Keys'
import KeyModal from '../components/KeyModal'
import Routes from '../pages/Routes'
import { makeRoute } from '../lib/routeForm'
import { api, errorMessage, storeSession } from '../lib/api'
import type { DashboardData } from '../types'

const plans = [{ id: 7, name: 'FREE', rate_limit_per_min: 10, monthly_quota: 500 }]
const key = {
  id: 42,
  plan_id: 7,
  key_prefix: 'th_live_ab',
  is_revoked: false,
  created_at: '2026-12-01T00:00:00Z',
}
const data: DashboardData = {
  plans,
  keys: [key],
  analytics: {
    month: '2026-12',
    request_count: 12,
    avg_latency_ms: 24,
    error_rate: 0.25,
    quota_usage: [
      { api_key_id: 42, plan_id: 7, is_revoked: false, used: 12, limit: 500, remaining: 488 },
    ],
  },
}
const json = (body: unknown, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
function mockWorkspace(role = 'DEVELOPER') {
  const fetcher = vi.fn(async (url: string) => {
    if (url === '/api/portal/me')
      return json({ id: 1, email: 'test@example.com', role, created_at: key.created_at })
    if (url === '/api/portal/keys') return json(data.keys)
    if (url === '/api/portal/plans') return json(plans)
    if (url === '/api/portal/analytics') return json(data.analytics)
    if (url === '/api/ready') return json({ status: 'ok' })
    if (url === '/api/admin/routes') return json([])
    throw new Error(`Unexpected URL: ${url}`)
  })
  vi.stubGlobal('fetch', fetcher)
  storeSession('test-portal-token')
  return fetcher
}

describe('portal session', () => {
  it('signs in using JSON credentials and passes the token to the session owner', async () => {
    const fetcher = vi.fn().mockResolvedValue(json({ access_token: 'new-token' }))
    vi.stubGlobal('fetch', fetcher)
    const onLogin = vi.fn()
    const user = userEvent.setup()
    render(<Auth expired={false} onLogin={onLogin} />)
    await user.type(screen.getByLabelText('Email address'), 'test@example.com')
    await user.type(screen.getByLabelText(/^Password/), 'long-password-123')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(onLogin).toHaveBeenCalledWith('new-token'))
    expect(fetcher).toHaveBeenCalledWith(
      '/api/portal/login',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ email: 'test@example.com', password: 'long-password-123' }),
      }),
    )
    expect(localStorage.length).toBe(0)
  })

  it('shows rejected credentials without creating a session', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'Invalid credentials' }, 401)))
    const onLogin = vi.fn()
    const user = userEvent.setup()
    render(<Auth expired={false} onLogin={onLogin} />)
    await user.type(screen.getByLabelText('Email address'), 'test@example.com')
    await user.type(screen.getByLabelText(/^Password/), 'long-password-123')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid credentials')
    expect(onLogin).not.toHaveBeenCalled()
  })

  it('registers then asks for sign-in without retaining the password', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ id: 2 }, 201)))
    const user = userEvent.setup()
    const onLogin = vi.fn()
    render(<Auth expired={false} onLogin={onLogin} />)
    await user.click(screen.getByRole('button', { name: 'Create an account' }))
    await user.type(screen.getByLabelText('Email address'), 'test@example.com')
    await user.type(screen.getByLabelText(/^Password/), 'long-password-123')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Your account is ready')
    expect(screen.getByLabelText(/^Password/)).toHaveValue('')
    expect(onLogin).not.toHaveBeenCalled()
  })

  it('loads real aggregates and keeps admin navigation out of a developer workspace', async () => {
    const fetcher = mockWorkspace()
    window.history.replaceState(null, '', '/#routes')
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument()
    expect(
      await screen.findByRole('progressbar', { name: 'Monthly usage for API key 42' }),
    ).toHaveAttribute('aria-valuenow', '12')
    expect(screen.queryByRole('link', { name: /API routes/ })).not.toBeInTheDocument()
    expect(fetcher.mock.calls.some(([url]) => url === '/api/admin/routes')).toBe(false)
  })

  it('allows an administrator to open route management', async () => {
    mockWorkspace('ADMIN')
    render(<App />)
    const link = await screen.findByRole('link', { name: /API routes/ })
    await userEvent.click(link)
    expect(await screen.findByRole('button', { name: 'Connect API' })).toBeInTheDocument()
  })

  it('clears expired sessions and returns to sign-in', async () => {
    storeSession('expired-token')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'Expired' }, 401)))
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('session has expired')
    expect(sessionStorage.length).toBe(0)
  })

  it('recovers from a temporary profile failure using Try again', async () => {
    const fetcher = mockWorkspace()
    fetcher.mockResolvedValueOnce(json({ detail: 'Temporarily unavailable' }, 503))
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument()
  })
})

describe('API key lifecycle', () => {
  it('shows a new secret once and never persists it in browser storage', async () => {
    const secret = 'th_live_test_only_secret'
    const fetcher = vi.fn().mockResolvedValue(json({ ...key, api_key: secret }, 201))
    vi.stubGlobal('fetch', fetcher)
    const close = vi.fn()
    const created = vi.fn()
    const user = userEvent.setup()
    const view = render(
      <KeyModal token="token" plans={plans} onClose={close} onCreated={created} />,
    )
    await user.click(screen.getByRole('button', { name: 'Create key' }))
    expect(await screen.findByLabelText('Your API key')).toHaveValue(secret)
    expect(fetcher).toHaveBeenCalledWith(
      '/api/portal/keys',
      expect.objectContaining({
        body: '{"plan_id":7}',
        headers: expect.objectContaining({ Authorization: 'Bearer token' }),
      }),
    )
    expect(created).toHaveBeenCalledOnce()
    expect(sessionStorage.length).toBe(0)
    expect(localStorage.length).toBe(0)
    await user.click(screen.getByRole('button', { name: /saved my key/ }))
    expect(close).toHaveBeenCalledOnce()
    view.unmount()
    render(<KeyModal token="token" plans={plans} onClose={close} onCreated={created} />)
    expect(screen.queryByLabelText('Your API key')).not.toBeInTheDocument()
  })

  it('requires confirmation before revoking a specific key', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetcher)
    const refresh = vi.fn()
    const user = userEvent.setup()
    render(<Keys token="token" data={data} onCreate={vi.fn()} onRefresh={refresh} />)
    await user.click(screen.getByRole('button', { name: 'Revoke key 42' }))
    expect(fetcher).not.toHaveBeenCalled()
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Revoke key' }))
    await waitFor(() => expect(refresh).toHaveBeenCalledOnce())
    expect(fetcher).toHaveBeenCalledWith(
      '/api/portal/keys/42',
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(screen.getByRole('status')).toHaveTextContent('was revoked')
  })
})

describe('route management', () => {
  it('creates a catalog route with response masking and caching from its template', async () => {
    const fetcher = vi.fn(async (_url: string, options: RequestInit) =>
      json(options.method === 'POST' ? { id: 1 } : []),
    )
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()
    render(<Routes token="admin-token" refreshVersion={0} />)
    await user.click(screen.getByRole('button', { name: 'Connect API' }))
    await user.selectOptions(screen.getByLabelText('Start with a template'), 'catalog')
    await user.click(screen.getByRole('button', { name: 'Create route' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const mutation = fetcher.mock.calls.find(([, options]) => options.method === 'POST')
    expect(JSON.parse(mutation![1].body as string)).toEqual({
      prefix: '/v1/catalog',
      target_url: 'http://catalog-python:8000',
      is_active: true,
      cache_ttl_sec: 30,
      transform_rules: {
        rename_request_fields: {},
        mask_response_fields: ['internal_cost_code', 'supplier_secret'],
      },
    })
  })

  it.each(['file:///private', 'http://user:password@example.com', 'https://example.com?secret=1'])(
    'rejects unsupported upstream URL %s',
    (target) => {
      expect(() => makeRoute('/v1/test', target, '0', true, [], '')).toThrow()
    },
  )

  it('rejects ambiguous renames before submitting', () => {
    expect(() =>
      makeRoute(
        '/v1/test',
        'http://billing-java:8080',
        '0',
        true,
        [
          { source: 'one', target: 'same' },
          { source: 'two', target: 'same' },
        ],
        '',
      ),
    ).toThrow(/unique/)
  })
})

describe('API failures', () => {
  it('reports rate limits with retry timing and does not retry a mutation', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValue(json({ detail: 'Too many requests' }, 429, { 'Retry-After': '30' }))
    vi.stubGlobal('fetch', fetcher)
    const error = await api('/portal/keys', { method: 'POST', data: {} }).catch((error) => error)
    expect(errorMessage(error)).toContain('Retry after 30 seconds')
    expect(fetcher).toHaveBeenCalledOnce()
  })

  it('rejects successful HTML responses instead of treating them as data', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>fallback</html>')))
    await expect(api('/portal/me')).rejects.toThrow('unexpected response')
  })
})

it('keeps the newest route response when an older refresh finishes late', async () => {
  let finishOld: (response: Response) => void = () => {
    throw new Error('Request not started')
  }
  const pending = new Promise<Response>((resolve) => {
    finishOld = resolve
  })
  const route = {
    id: 1,
    prefix: '/v1/current',
    target_url: 'http://catalog-python:8000',
    is_active: true,
    cache_ttl_sec: 0,
    transform_rules: { rename_request_fields: {}, mask_response_fields: [] },
    created_at: key.created_at,
  }
  const fetcher = vi
    .fn()
    .mockReturnValueOnce(pending)
    .mockResolvedValueOnce(json([route]))
  vi.stubGlobal('fetch', fetcher)
  const view = render(<Routes token="token" refreshVersion={0} />)
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1))
  view.rerender(<Routes token="token" refreshVersion={1} />)
  expect(await screen.findByText('/v1/current')).toBeInTheDocument()
  await act(async () => {
    finishOld(json([{ ...route, prefix: '/v1/stale' }]))
  })
  expect(screen.getByText('/v1/current')).toBeInTheDocument()
  expect(screen.queryByText('/v1/stale')).not.toBeInTheDocument()
})
