import type { RouteInput } from '../types'

export interface RenameRow {
  source: string
  target: string
}
export function makeRoute(
  prefix: string,
  target: string,
  ttl: string,
  active: boolean,
  renames: RenameRow[],
  mask: string,
): RouteInput {
  if (!/^\/v1\/[a-z][a-z0-9-]{0,63}$/.test(prefix))
    throw new Error(
      'Use a prefix such as /v1/billing, with lowercase letters, numbers, and hyphens.',
    )
  let url: URL
  try {
    url = new URL(target)
  } catch {
    throw new Error('Enter a complete upstream URL, such as http://billing-java:8080.')
  }
  if (
    !['http:', 'https:'].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    /\s|\\/.test(target)
  )
    throw new Error('Use an HTTP(S) URL without credentials, query parameters, or a fragment.')
  const cache_ttl_sec = Number(ttl)
  if (!ttl.trim() || !Number.isInteger(cache_ttl_sec) || cache_ttl_sec < 0 || cache_ttl_sec > 86400)
    throw new Error('Cache lifetime must be a whole number between 0 and 86400 seconds.')
  const rows = renames
    .map((row) => ({ source: row.source.trim(), target: row.target.trim() }))
    .filter((row) => row.source || row.target)
  if (
    rows.some(
      (row) => !row.source || !row.target || row.source.length > 128 || row.target.length > 128,
    )
  )
    throw new Error('Every rename needs a source and destination, each up to 128 characters.')
  if (
    new Set(rows.map((row) => row.source)).size !== rows.length ||
    new Set(rows.map((row) => row.target)).size !== rows.length
  )
    throw new Error('Rename sources and destinations must each be unique.')
  const mask_response_fields = [
    ...new Set(
      mask
        .split(/[,\n]/)
        .map((field) => field.trim())
        .filter(Boolean),
    ),
  ]
  if (mask_response_fields.some((name) => name.length > 128))
    throw new Error('Masked field names cannot exceed 128 characters.')
  return {
    prefix,
    target_url: target,
    cache_ttl_sec,
    is_active: active,
    transform_rules: {
      rename_request_fields: Object.fromEntries(rows.map((row) => [row.source, row.target])),
      mask_response_fields,
    },
  }
}
