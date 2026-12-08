# Gateway reference

[Back to the project overview](../README.md)

Detailed API behavior, demo seeding and operating notes. Commands in this guide
use Windows CMD unless marked otherwise and run from the repository root.

## Demo seed behavior

`scripts/seed_demo.py` uses the configured PostgreSQL/Redis connections. It is a
trusted local administrative command, not an HTTP endpoint. It:

- Ensures FREE (10/minute, 500/month) and PRO (100/minute, 50,000/month) exist.
  Existing plan settings are preserved.
- Creates `demo-admin@example.com` and `demo-developer@example.com` if absent,
  generating random passwords and printing them only on account creation.
- Preserves existing passwords and refuses to change an existing user's role.
- Creates or updates `/v1/billing` and `/v1/catalog`, enables them, and configures
  billing field renaming plus catalog masking and a 30-second GET cache.
- Issues a **new PRO key on every run**, returning plaintext once. Previous keys
  remain active; revoke unused ones through the portal. Use `--plan FREE` to
  demonstrate the lower limit.

Account emails can be changed with `--admin-email` and `--developer-email`.
Optional `DEMO_ADMIN_PASSWORD`/`DEMO_DEVELOPER_PASSWORD` environment variables
choose passwords for **new** accounts only (12–128 characters). They must be set
in the process executing the script, e.g. passed explicitly with Compose `exec -e`.
Do not publish the seed output; it contains credentials.

Repeat verification without issuing another key:

```bat
set "DEMO_API_KEY=th_live_replace_with_your_printed_key"
docker compose exec -T -e DEMO_API_KEY=%DEMO_API_KEY% gateway python scripts/smoke_demo.py
```

## Sample workflows (CMD)

Set the key printed by the seed command:

```bat
set "API_KEY=th_live_replace_with_your_printed_key"
curl.exe -i http://127.0.0.1:8000/v1/catalog/items -H "X-API-Key: %API_KEY%"
curl.exe -i http://127.0.0.1:8000/v1/catalog/items -H "X-API-Key: %API_KEY%"
curl.exe -i -X POST http://127.0.0.1:8000/v1/billing/charge -H "X-API-Key: %API_KEY%" -H "Idempotency-Key: demo-charge-1" -H "Content-Type: application/json" -d "{\"user_id\":7,\"amount_inr\":500}"
curl.exe -i -X POST http://127.0.0.1:8000/v1/billing/charge -H "X-API-Key: %API_KEY%" -H "Idempotency-Key: demo-charge-1" -H "Content-Type: application/json" -d "{\"user_id\":7,\"amount_inr\":500}"
curl.exe http://127.0.0.1:8000/v1/billing/invoices/7 -H "X-API-Key: %API_KEY%"
```

Catalog responses omit `internal_cost_code` and `supplier_secret`. The second GET
reports `X-Cache: HIT`; both charge requests return the same transaction ID.

Register a separate developer and log in:

```bat
curl.exe -X POST http://127.0.0.1:8000/portal/register -H "Content-Type: application/json" -d "{\"email\":\"developer@example.com\",\"password\":\"choose-a-long-password\"}"
curl.exe -X POST http://127.0.0.1:8000/portal/login -H "Content-Type: application/json" -d "{\"email\":\"developer@example.com\",\"password\":\"choose-a-long-password\"}"
set "TOKEN=replace_with_returned_access_token"
curl.exe http://127.0.0.1:8000/portal/plans -H "Authorization: Bearer %TOKEN%"
curl.exe -X POST http://127.0.0.1:8000/portal/keys -H "Authorization: Bearer %TOKEN%" -H "Content-Type: application/json" -d "{}"
curl.exe http://127.0.0.1:8000/portal/analytics -H "Authorization: Bearer %TOKEN%"
curl.exe http://127.0.0.1:8000/portal/keys -H "Authorization: Bearer %TOKEN%"
```

An empty key-creation object selects FREE. Use `{"plan_id": <id from plans>}` for
another plan. This is demo plan selection, not payment-backed entitlement.
Revoke a key with `DELETE /portal/keys/{id}` using its owner's portal JWT.
The plaintext `th_live_<32-hex>` key is returned once; PostgreSQL stores its SHA-256
hash and a ten-character prefix, while Redis holds only nonsecret metadata.

Log in as the seeded administrator to manage routes. `/admin/routes` supports
GET/POST and `/admin/routes/{id}` supports PATCH. Use the returned IDs rather than
assuming them. A PATCH `transform_rules` replaces that object; other omitted
fields remain unchanged. Only database-verified administrators can edit routes.

## Proxy behavior and boundaries

Every managed request resolves a stored route, authenticates `X-API-Key`, and
atomically checks its fixed minute and UTC calendar-month budgets using Redis Lua.
Admitted attempts count, including cached responses, idempotent replays, circuit
denials and upstream errors. Rejected 429s do not increment either counter.
Quotas are per key, so separate keys have separate budgets.

| Feature | Behavior |
| --- | --- |
| Limits | `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, `X-Quota-Limit`, `X-Quota-Remaining`; 429 includes `Retry-After` |
| Request transform | Renames top-level fields, preserves decimal precision, rejects duplicate/colliding keys |
| Response mask | Removes configured keys recursively, including objects inside arrays; unsafe-to-mask responses produce 502 |
| Identity | Fresh UUIDv4 correlation ID per request; developer ID forwarded as `X-Tenant-ID`; client credentials/spoofed identity stripped |
| Idempotency | POST/PUT records last 24 hours; identical requests replay; different method/path/query/body/forwarded headers or pending requests return 409 |
| GET cache | Successful masked responses cached per API key, route config, URL/query and forwarded headers; HIT/MISS response header |
| Circuit breaker | Five consecutive 5xx/transport failures open the route for 30 seconds; one HALF_OPEN probe; non-5xx resets, including billing's 201 |
| Telemetry | FastAPI background tasks insert request logs with separate DB sessions; no request bodies, API-key plaintext or query strings |

API-key cache hits still confirm identity and revocation in PostgreSQL. Route
cache fills use invalidation generations; failed post-commit invalidation can
leave old metadata until its bounded TTL expires. Retry failed admin operations.
Redis or PostgreSQL failures during admission fail closed with 503.

Once forwarding a write starts, timeout/error outcomes are retained rather than
automatically retried. A worker crash or failed result save can leave a PENDING
reservation for 24 hours. Reconcile invoices before using a new idempotency key.
Redis data loss or TTL expiry removes this protection: it is not a durable,
ledger-level exactly-once guarantee. Redis uses AOF and a no-eviction policy, but
those do not eliminate all data-loss scenarios.

Private/no-store/no-cache responses, Set-Cookie, Vary: *, range and conditional
requests are excluded from GET caching. Upstream sessions are never shared via
HTTPX cookies. Cache hits and completed idempotency replays can be served while a
circuit is open, after authentication and quota checks.

Telemetry is best effort: background task failure does not replace the response,
and process termination can lose logs. Analytics report the current UTC month:
request count, average latency, error fraction (status >= 400), and per-key quota
usage from Redis. They can briefly lag responses. Revoked keys retain history.

Request/response bodies are buffered and bounded (1 MiB / 4 MiB by default).
Streaming/SSE and WebSockets are outside this implementation. Redirects are not
followed. Tenant headers provide context; the demo services do not enforce
tenant-level invoice ownership. JWT login and API keys serve different purposes.

## Configuration

| Variable | Meaning |
| --- | --- |
| `JWT_SECRET` | Required random HS256 secret of at least 32 characters |
| `JWT_EXPIRE_MINUTES` | Portal token lifetime, default 60; optional issuer/audience settings also supported |
| `POSTGRES_PASSWORD` | Compose development DB password; default `gateway` |
| `GATEWAY_PORT`, `POSTGRES_PORT`, `REDIS_PORT` | Compose loopback host ports: 8000, 5432, 6379 |
| `FRONTEND_PORT`, `GRAFANA_PORT` | Dashboard port 3000; optional Grafana port 3001 |
| `DATABASE_URL` | Local SQLAlchemy `postgresql+asyncpg://` URL |
| `DATABASE_PASSWORD` | Optional raw password override; Compose supplies it separately so URL punctuation is handled correctly |
| `REDIS_URL` | Redis URL; Compose uses `redis://redis:6379/0` |
| `API_KEY_CACHE_TTL_SEC`, `ROUTE_CACHE_TTL_SEC` | Metadata TTLs, each default 60 and maximum 300 seconds |
| `PROXY_TIMEOUT_SECONDS` | Upstream and request-body deadlines, each default 30 seconds |
| `PROXY_MAX_REQUEST_BYTES`, `PROXY_MAX_RESPONSE_BYTES` | Body limits, default 1048576 / 4194304 |
| `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD` | Optional initial admin; never promotes an existing email or resets its password |
| `ENABLE_LEGACY_PROXY` | Default false; Compose fixes it false |

Compose explicitly configures container environments; arbitrary `.env` entries
are not automatically forwarded. Edit `gateway.environment` or use an override
file to change container proxy settings. Passwords and the example DB account
are for local development. Tables are bootstrapped with `create_all` and a
PostgreSQL advisory lock; this is not a versioned migration system.

## Operations and troubleshooting

```bat
docker compose ps
docker compose logs --tail=80 gateway billing-java catalog-python
curl.exe http://127.0.0.1:8000/ready
docker compose stop
docker compose start
```

`/health` is gateway liveness; `/ready` checks PostgreSQL and Redis. Billing health
also checks its database; catalog has no external dependency. Startup waits for
healthy dependencies, while the gateway's runtime circuit breaker handles later
upstream failures. Healthchecks report unhealthy state; Docker does not restart a
container solely because a healthcheck fails.

For a circuit demo, stop catalog with `docker compose stop catalog-python`, make
six requests to an uncached URL such as `/v1/catalog/items?probe=down`, and observe
OPEN on the sixth. Start catalog, wait 30 seconds, and request again for recovery.
Use a PRO key so the minute quota does not obscure the breaker result.

- **JWT_SECRET missing:** configure it in `.env` or the current CMD window. Even
  `docker compose up postgres redis` validates the whole Compose file.
- **Port occupied:** stop the known conflicting host process, or change the relevant
  host-port variable. Do not kill an unknown process just to free a port.
- **New password rejected with an old volume:** changing environment variables does
  not reset existing PostgreSQL credentials. Keep the original password or perform
  an intentional database password change.
- **Build download failure:** verify Docker Desktop internet/proxy access and retry.
- **Seed role conflict:** use another demo email; the script deliberately does not
  elevate an existing registered developer.
- **Smoke returns 429:** wait for the minute reset or inspect monthly usage. The
  seed uses PRO by default; repeated runs issue additional keys.

`docker compose down` removes containers/network while retaining named data
volumes. Do not add `-v` unless you intend to erase the database and Redis data.
The optional sample backend supports legacy-proxy development and is not a service
in the default Compose stack.

Optional existing Prometheus/Grafana configuration can be started with
`docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d`.
Grafana is at http://127.0.0.1:3001, leaving port 3000 for the React dashboard.
The gateway exposes `/metrics`. Change the demo Grafana password before sharing
that optional dashboard; it is monitoring, not a developer portal frontend.
