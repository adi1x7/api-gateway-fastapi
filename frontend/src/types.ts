export interface Developer {
  id: number
  email: string
  role: 'DEVELOPER' | 'ADMIN'
  created_at: string
}
export interface Token {
  access_token: string
  token_type: string
  expires_in: number
}
export interface Plan {
  id: number
  name: string
  rate_limit_per_min: number
  monthly_quota: number
}
export interface ApiKey {
  id: number
  plan_id: number
  key_prefix: string
  is_revoked: boolean
  created_at: string
}
export interface CreatedKey extends ApiKey {
  api_key: string
}
export interface Quota {
  api_key_id: number
  plan_id: number
  is_revoked: boolean
  used: number
  limit: number
  remaining: number
}
export interface Analytics {
  month: string
  request_count: number
  avg_latency_ms: number
  error_rate: number
  quota_usage: Quota[]
}
export interface TransformRules {
  rename_request_fields: Record<string, string>
  mask_response_fields: string[]
}
export interface RouteInput {
  prefix: string
  target_url: string
  is_active: boolean
  cache_ttl_sec: number
  transform_rules: TransformRules
}
export interface ApiRoute extends RouteInput {
  id: number
  created_at: string
}
export type Page = 'overview' | 'keys' | 'plans' | 'routes'
export interface DashboardData {
  keys: ApiKey[]
  plans: Plan[]
  analytics: Analytics
}
