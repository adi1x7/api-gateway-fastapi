# Design notes

This guide explains the boundaries that matter when changing the project. See the
[README](../README.md) for setup and the [reference](reference.md) for API behavior.

## Control plane and request forwarding

The control plane manages accounts, keys, plans and routes. Its endpoints live in
`gateway/app/routers/auth.py`, `admin.py` and `analytics.py`. PostgreSQL is the
source of truth for identity, revocation and configuration.

The managed proxy in `gateway/app/routers/proxy.py` handles `/v1` traffic. It
coordinates the pipeline; individual modules implement metadata lookup, HTTP
forwarding, quotas, transformations, caching and circuit state. Keeping these
operations separate lets their failure cases be tested without a live upstream.

The optional legacy proxy has separate controls and is disabled by default.
Changes to managed routing should not be implemented in that compatibility path.

## Authentication boundaries

A portal JWT identifies a developer. The backend reads the developer's current
database role before allowing administration; the React navigation is only a UI
convenience. API keys identify managed API requests and are hashed before lookup.
Their plaintext is returned once when created.

The gateway strips client credentials and client-supplied tenant/correlation
headers before forwarding. It supplies its own identity headers. Those headers
provide context; the demo billing service does not yet enforce invoice ownership
by tenant. Downstream services remain internal in the normal Compose stack.

## Redis coordination

Minute and calendar-month budgets are consumed together in a Lua script so
concurrent workers cannot independently admit requests beyond the configured
limit. Budgets are per API key. Admitted cache hits and idempotent replays still
consume quota; rejected requests do not increment the counters.

Idempotency has two states: a reserved write is `PENDING`, and a saved result is
`DONE`. Each reservation has an owner token so another worker cannot release or
complete it. Once a write might have reached the upstream, uncertain outcomes
remain reserved. Automatically releasing them could execute the write twice.
Redis expiry and data loss remain limits of this approach.

The circuit breaker gives one worker a leased probe after its cooldown. An epoch
and owner token prevent responses from an earlier circuit opening or an expired
probe from resetting newer state.

## Data and transaction boundaries

Each gateway request gets its own SQLAlchemy session. Background telemetry opens
a separate session because the request's session may already be closed. Logging
is best effort; its failure does not replace a successful upstream response.

Java billing borrows a JDBC connection for each operation. Charges use an explicit
transaction, and a response is returned only after commit. Monetary values use
`BigDecimal` and PostgreSQL `NUMERIC`, with invalid precision rejected rather than
rounded. The catalog uses fixed demo inventory and has no database dependency.

## Frontend boundaries

`frontend/src/pages/` contains screens, `components/` contains shared UI and
dialogs, and `layouts/` contains the authenticated workspace. API calls and
form/navigation helpers live in `lib/`; response contracts live in `types.ts`.

The API client centralizes JSON errors and session-expiry events. Mutation requests
are not automatically retried because a failed response does not prove that a
write failed. Fetch effects use cancellation guards so late responses cannot
replace a newer screen's state.

The JWT is held in tab-scoped session storage; new API-key secrets remain in dialog
state only. Nginx and Vite proxy `/api` on the same origin. The dashboard never
receives the gateway's signing secret or database credentials.

## Verification

Pure transformations and HTTP contracts are tested independently. Real Redis and
PostgreSQL tests cover Lua coordination, persistence and the proxy pipeline. A
Compose smoke check verifies the built gateway against the actual Java and Python
services. React tests exercise user interactions with mocked responses; the CI
HTTP checks cover portal workflows through Nginx. Neither replaces the browser
acceptance check in the [development guide](development.md#browser-acceptance-check).
