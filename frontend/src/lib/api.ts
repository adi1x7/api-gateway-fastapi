export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public retryAfter: string | null = null,
  ) {
    super(message)
  }
}

interface Options {
  token?: string
  method?: string
  data?: unknown
  signal?: AbortSignal
}
export async function api<T>(
  path: string,
  { token, method = 'GET', data, signal }: Options = {},
): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      signal,
      cache: 'no-store',
      credentials: 'omit',
      headers: {
        Accept: 'application/json',
        ...(data !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      ...(data !== undefined ? { body: JSON.stringify(data) } : {}),
    })
  } catch (error) {
    if ((error as Error).name === 'AbortError') throw error
    throw new ApiError(
      0,
      'Cannot reach the gateway. Check that your services are running and try again.',
    )
  }
  const body = response.status === 204 ? undefined : await response.json().catch(() => undefined)
  if (!response.ok) {
    if (response.status === 401 && token)
      window.dispatchEvent(new CustomEvent('gateway:expired', { detail: token }))
    const message = body?.error?.message || (typeof body?.detail === 'string' ? body.detail : null)
    throw new ApiError(
      response.status,
      message ||
        (response.status === 422
          ? 'Please check the form values and try again.'
          : `Request failed (${response.status}). Try again shortly.`),
      response.headers.get('retry-after'),
    )
  }
  if (response.status !== 204 && body === undefined)
    throw new ApiError(502, 'The gateway returned an unexpected response.')
  return body as T
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError && error.retryAfter)
    return `${error.message} Retry after ${error.retryAfter} seconds.`
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

const storageKey = 'gateway.portal.session'
export function readSession(): string {
  try {
    return sessionStorage.getItem(storageKey) || ''
  } catch {
    return ''
  }
}
export function storeSession(token: string) {
  try {
    if (token) sessionStorage.setItem(storageKey, token)
    else sessionStorage.removeItem(storageKey)
  } catch {
    /* Memory-only session when browser storage is unavailable. */
  }
}
