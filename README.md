# Multi-Service API Gateway & Developer Portal

A full-stack API management platform that gives teams one secure entry point for
services written in different languages, plus a developer portal for managing
access, usage and routing.

## Product tour

| Developer overview | API key management |
| --- | --- |
| ![Developer dashboard showing request volume, latency, error rate and monthly quota usage](docs/images/dashboard-overview.png) | ![API key management showing plans, key status and monthly usage](docs/images/dashboard-api-keys.png) |
| Monitor traffic, latency, errors, active keys and quota consumption from one workspace. | Create and revoke credentials while exposing only safe key prefixes after creation. |

| Admin route management | Request transformation |
| --- | --- |
| ![Administrator route management for the Java billing and Python catalog services](docs/images/admin-routes.png) | ![Billing route editor mapping snake case request fields to camel case](docs/images/admin-route-editor.png) |
| Configure upstreams, route availability, GET caching and transformation rules at runtime. | Adapt `user_id` to `userId` and `amount_inr` to `amountInr` without changing either client or service. |

## The problem

An application rarely depends on just one service. It might use a Java service
for billing and a Python service for its product catalog. Each service has its
own address, data format and failure behavior. As more clients use them, someone
also needs to manage access, control traffic and understand how the APIs are used.

Putting that work into every client or repeating it in every service makes the
system harder to maintain. A simple retry can create two billing entries, an
internal field can appear in a public response, and a slow service can keep
receiving requests even when it cannot handle them.

This project puts a gateway in front of those services and gives developers a
dashboard to manage their access. It brings together API management, service
integration and a developer portal in one runnable application.

## What the project aims to do

- Give clients one entry point for services built with different technologies.
- Let developers register, create API keys and see their usage.
- Enforce per-minute limits and monthly quotas for each API key.
- Adapt request and response formats without changing the downstream services.
- Handle repeated requests and upstream failures in a predictable way.
- Let administrators change routes, caching and transformation rules through a UI.
- Make the complete system easy to run locally with Docker Compose.

## How it works

There are two ways to interact with the platform. Developers sign in to the React
dashboard to manage keys and view usage. Applications use those keys to call the
gateway's `/v1` endpoints. Portal sessions use JWTs; API calls use `X-API-Key`.

For a managed API request, the gateway finds the configured route, validates the
key and checks its Redis-backed usage limits. It can replay an idempotent response
or serve a cached GET. When it forwards a request, it applies the configured
transformations and checks whether the upstream circuit is open. Responses are
masked where required, and request metadata is recorded for analytics.

The two included services make these behaviors easy to see:

| Example | What the gateway does |
| --- | --- |
| Send `user_id` and `amount_inr` to `/v1/billing/charge` | Renames them to the Java service's `userId` and `amountInr` |
| Repeat the same charge with the same `Idempotency-Key` | Replays the saved response while the idempotency record remains valid |
| Request `/v1/catalog/items` | Removes `internal_cost_code` and `supplier_secret` from the response |
| Repeat a catalog GET | Serves the cached response when available and reports `X-Cache: HIT` |
| Exceed a key's limit | Returns `429` with rate-limit and retry information |
| An upstream repeatedly fails | Opens its circuit temporarily and fails new upstream attempts quickly |

```mermaid
flowchart TD
    Browser[Developer or admin browser] --> UI[React dashboard / Nginx]
    UI --> Gateway[FastAPI gateway]
    Client[Application using an API key] --> Gateway
    Gateway --> Postgres[(PostgreSQL)]
    Gateway --> Redis[(Redis)]
    Gateway --> Billing[Java billing service]
    Gateway --> Catalog[Python catalog service]
    Billing --> Postgres
```

PostgreSQL holds the durable records. Redis holds short-lived state used to admit,
cache and coordinate requests. Billing and catalog are internal services in the
default Compose setup; clients reach them through the gateway.

## Tools and technologies

| Technology | Role in this project |
| --- | --- |
| Python + FastAPI | Gateway, developer/admin endpoints, analytics and the catalog service |
| Pydantic | Request validation, response schemas and environment configuration |
| SQLAlchemy 2 + asyncpg | Asynchronous access to PostgreSQL from the gateway |
| PostgreSQL | Developers, plans, API-key hashes, routes, request logs and billing ledger |
| Redis + Lua | Atomic rate/quota checks, metadata and GET caches, idempotency records and circuit-breaker state |
| HTTPX | Asynchronous forwarding from the gateway to downstream services |
| JWT, Argon2 and SHA-256 | Portal authentication, password hashing and API-key hashing respectively |
| Java 17 + JDK HttpServer | Framework-free billing HTTP service |
| JDBC + HikariCP | Billing transactions and pooled PostgreSQL connections |
| Jackson + Maven | Java JSON handling, dependency management, build and test execution |
| React + TypeScript | Developer and administrator dashboard |
| Vite + Nginx | Frontend development/build tooling and containerized static hosting with API proxying |
| Docker + Docker Compose | Builds and runs all six services with healthchecks and persistent data volumes |
| pytest, JUnit 5, Vitest + Testing Library | Python integration tests, Java tests and React interaction tests |
| Ruff, ESLint + Prettier | Consistent formatting, import checks and Python/TypeScript linting |
| GitHub Actions | Automated test, build and container smoke-check workflow |
| Prometheus + Grafana (optional) | Gateway metrics collection and operational monitoring |

## What you can do in the dashboard

**Developers** can register and sign in, create FREE or PRO keys, copy a new key
once, revoke unused keys, and view monthly requests, average latency, error rate
and remaining quota.

**Administrators** have an additional route-management screen. They can connect
an upstream, enable or disable a route, set its GET cache lifetime, rename request
fields and choose fields to hide from responses. The backend verifies the user's
role for every admin operation.

The overview shows the signed-in account's actual current-month data. Route
enablement is a configuration setting, not a live upstream health indicator.

## Quick start

### 1. Clone the repository

Install [Git](https://git-scm.com/downloads) and
[Docker with Docker Compose](https://docs.docker.com/get-started/get-docker/).
On Windows and macOS, start Docker Desktop; use Linux containers on Windows.
Docker builds the application dependencies, so local Python, Node.js, Maven and
Java installations are not required for this setup.

```sh
git clone https://github.com/adi1x7/api-gateway-fastapi.git
cd api-gateway-fastapi
```

### 2. Create your local configuration

Copy the example once, using the command for your terminal:

| Terminal | Command |
| --- | --- |
| Windows CMD | `if not exist .env copy .env.example .env` |
| PowerShell | `if (!(Test-Path .env)) { Copy-Item .env.example .env }` |
| macOS / Linux | `test -f .env || cp .env.example .env` |

Generate a random JWT secret using Docker:

```sh
docker run --rm python:3.12-alpine python -c "import secrets; print(secrets.token_hex(32))"
```

Open `.env` in a text editor and paste the generated value after `JWT_SECRET=`.
Keep it for subsequent runs. The remaining defaults are suitable for a local
demo. `.env` is ignored by Git; `.env.example` is the shareable template.

### 3. Build, start and seed

These commands work in CMD, PowerShell and macOS/Linux terminals:

```sh
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps
docker compose exec -T gateway python scripts/seed_demo.py --verify
```

The first build downloads dependencies and may take several minutes. Once all six
services are healthy, the seed command creates demo accounts, plans and routes,
then prints a new API key and verifies the billing/catalog workflow. Save the
generated passwords and key privately: they are shown only when created.

| Open | Address |
| --- | --- |
| Dashboard | [http://127.0.0.1:3000](http://127.0.0.1:3000) |
| Interactive API documentation | [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) |
| Gateway readiness | [http://127.0.0.1:8000/ready](http://127.0.0.1:8000/ready) |

Sign in with the printed credentials for `demo-developer@example.com` or
`demo-admin@example.com`. You can also register a new developer in the dashboard.
The admin account exposes the route-management screen.

Re-running the seed preserves existing passwords and keys, updates the two demo
routes, and issues another PRO key. It does not recover forgotten passwords.
The verification creates a demo invoice and leaves it available for inspection.

### 4. Try an API call

Replace `YOUR_API_KEY` with the key you saved. On Windows, use `curl.exe` in place
of `curl` to avoid PowerShell's older alias:

```sh
curl -i "http://127.0.0.1:8000/v1/catalog/items" -H "X-API-Key: YOUR_API_KEY"
```

Run it twice. The JSON should omit the catalog's internal fields, and the second
response should report `X-Cache: HIT`. Refresh the dashboard to see the key's usage.

For a charge, save this as a temporary `charge.json` file:

```json
{"user_id": 7, "amount_inr": 500}
```

```sh
curl -i "http://127.0.0.1:8000/v1/billing/charge" -H "X-API-Key: YOUR_API_KEY" -H "Idempotency-Key: example-charge-1" -H "Content-Type: application/json" --data-binary @charge.json
```

Repeat the command with the same key and body to see the same transaction replayed.
Use a different idempotency key for a separate charge. Delete the temporary JSON
file when finished; the billing service records demo entries, not real payments.

### Stop or restart

```sh
docker compose stop
docker compose start
```

Named volumes preserve PostgreSQL and Redis data. `docker compose down` also keeps
those volumes; adding `-v` deletes them. If a port is occupied, change
`FRONTEND_PORT`, `GATEWAY_PORT`, `POSTGRES_PORT` or `REDIS_PORT` in `.env` and run
`docker compose up -d` again. Keep the existing database password when reusing a
PostgreSQL volume: changing `.env` does not reset that database's password.

## Development and testing

The repository includes Python tests for gateway behavior, Java tests for billing,
and React interaction tests. Some tests use real PostgreSQL, Redis and downstream
services; the frontend unit tests use mocked API responses.

- [Development guide](docs/development.md): local environments, test commands, CI
  coverage and a browser acceptance checklist.
- [Design notes](docs/architecture.md): authentication boundaries, transactions,
  Redis coordination and the frontend structure.
- [Gateway reference](docs/reference.md): API examples, configuration, cache and
  quota semantics, seed behavior and troubleshooting.
- [Billing service](services/billing-java/README.md) and
  [catalog service](services/catalog-python/README.md): individual API contracts.
- [Contributing](CONTRIBUTING.md): how to prepare and check a change.

## Repository layout

| Path | Contents |
| --- | --- |
| `gateway/app/` | Control plane, models, schemas, proxy and middleware |
| `gateway/tests/` | Gateway unit and integration tests |
| `frontend/` | React dashboard, tests, Vite configuration and Nginx image |
| `services/billing-java/` | Java billing service, ledger schema and JUnit tests |
| `services/catalog-python/` | Python catalog service and tests |
| `scripts/` | Demo seed and live-stack smoke verification |
| `docs/` | Development and operating guides |
| `.github/` | CI workflow and its test-only Compose override |
| `observability/` | Optional Prometheus/Grafana configuration |
| `docker-compose.yml` | Six-service local stack |

The default stack uses the managed gateway under `gateway/`. The `app/` entry
point and `sample_backend/` support the optional legacy proxy, which is disabled
by default.

## Current scope and next steps

This is a development and portfolio project demonstrating API-management patterns.
FREE and PRO are demo quota plans; there is no checkout, paid entitlement system
or marketplace for third-party API publishers.

Before a public production deployment, the main remaining work includes versioned
database migrations, stronger tenant isolation in billing, production session and
secret management, and load/security testing. The dashboard currently stores its
portal JWT in tab-scoped session storage; JavaScript on the page can read it.

Idempotency depends on Redis retention and its 24-hour expiry. It does not provide
a durable exactly-once billing guarantee. Request logging is best effort, and the
proxy buffers bounded bodies rather than supporting streaming or WebSockets.
See the [reference](docs/reference.md#proxy-behavior-and-boundaries) for details.

## License

Released under the [MIT License](LICENSE).
