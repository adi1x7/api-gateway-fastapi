# Development and testing

[Back to the project overview](../README.md)

The Docker quick start needs only Git and Docker. To edit or test services on your
host, install Python 3.11+, Node.js 22.12+ (22 LTS is used in CI), and a JDK 17+
with Maven. Run the following commands from the repository root.

## Tests and local development

Install Python 3.11+ dependencies for tests or host development:

```bat
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q -m "not integration"
```

The Python suite contains **172 cases**: 169 without external infrastructure and three
integration cases. It covers control-plane security, actual Lua concurrency,
transformations, cache isolation, idempotency, breaker transitions, telemetry,
seed preservation/rollback, readiness and smoke-check failure detection.

With the Compose PostgreSQL/Redis services healthy:

```bat
set "TEST_DATABASE_URL=postgresql+asyncpg://gateway:gateway@127.0.0.1:5432/gateway"
set "TEST_REDIS_URL=redis://127.0.0.1:6379/15"
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: **171 passed, 1 skipped** when the live-service URLs are unset. Tests use
random PostgreSQL schemas and owned Redis keys; they never flush Redis or drop a
database. Adjust credentials/ports if customized. Use IPv4 `127.0.0.1` because the
Compose host ports are bound to IPv4 loopback.

For the optional host-based live-service test, start services in separate CMD
windows. These host processes are separate from Compose's internal services:

```bat
REM If needed, set JAVA_HOME to the directory of your installed JDK 17+.
set "BILLING_PORT=8081"
mvn -f services\billing-java\pom.xml compile exec:java
```

```bat
.\.venv\Scripts\python.exe -m uvicorn catalog.main:app --app-dir services\catalog-python --host 127.0.0.1 --port 8001
```

Then in the test window, retaining the database/Redis variables:

```bat
set "TEST_BILLING_URL=http://127.0.0.1:8081"
set "TEST_CATALOG_URL=http://127.0.0.1:8001"
.\.venv\Scripts\python.exe -m pytest -q
set "TEST_BILLING_DB_URL=jdbc:postgresql://127.0.0.1:5432/gateway"
mvn -f services\billing-java\pom.xml -Pintegration test
```

Expected: **172 Python tests** and **35 JUnit tests** passing with no skips. The
live-service test leaves one demo invoice. The gateway runs in-process for pytest;
no separate gateway server is needed. Compose smoke verification is a separate
required check: host tests alone do not prove the built containers work.

For a fully host-run gateway, start it with
`.\.venv\Scripts\python.exe -m uvicorn gateway.app.main:app --reload`, and seed local
targets with:

```bat
.\.venv\Scripts\python.exe scripts/seed_demo.py --billing-url http://127.0.0.1:8081 --catalog-url http://127.0.0.1:8001 --verify
```

This updates the same demo route prefixes. Re-run the container seed when moving
back to Compose. The `app.main:app` compatibility entry point still works.

## Shell equivalents

The examples above use Windows CMD. In PowerShell, use
`$env:TEST_REDIS_URL = "redis://127.0.0.1:6379/15"` to set an environment variable.
On macOS/Linux, use `export TEST_REDIS_URL="redis://127.0.0.1:6379/15"`.
Apply the same substitution for the database and downstream URL variables.

For a Python environment on macOS/Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q -m "not integration"
```

## Frontend

With the gateway running at port 8000:

```sh
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173. Set `GATEWAY_URL` before starting Vite if the gateway
uses another port. Browser requests to `/api/*` are proxied to FastAPI.

```sh
npm test
npm run build
```

The React tests use jsdom and mocked HTTP responses. They cover registration,
login, session expiry/recovery, role-specific navigation, one-time key display,
revocation confirmation and route creation/validation. A passing build and these
tests do not establish that the browser and running services work together.

## Continuous integration

[The GitHub Actions workflow](../.github/workflows/ci.yml) runs on pushes and pull
requests. One job checks React tests and the production build. Another builds the
six-service Compose stack, runs Python and Java integration tests, exercises the
seed smoke check, and checks registration, login, key creation, catalog caching,
quota usage and revocation through the frontend HTTP proxy. It generates its own JWT
secret and uses disposable runner data; no repository secrets are required.
The CI-only Compose override publishes billing and catalog on loopback so the
host integration tests can reach them. Normal Compose keeps them internal.

Both jobs also enforce lint and formatting checks. See the
[contribution guide](../CONTRIBUTING.md#code-style) for the local commands.
The workflow must complete on GitHub before its result can be treated as verified.
It does not automate a full browser session.

## Browser acceptance check

After building the complete stack:

1. Register a developer, log in, reload the page, and sign out.
2. Create a key, save it, and call `/v1/catalog/items`; confirm internal fields are absent.
3. Refresh the overview and check that the key's quota usage increases.
4. Revoke the key and confirm that another API request returns 401.
5. Sign in as the seeded admin. Create a temporary route to catalog, disable it,
   and confirm forwarding stops. Re-enable it and verify forwarding resumes.
6. Check that developer navigation excludes admin routes and that direct admin
   API calls with a developer JWT return 403.
7. Check a narrow browser window, keyboard navigation, error states and session expiry.

Use a dedicated demo key and route for these checks so existing integrations are
not interrupted. The frontend's readiness indicator checks the gateway's database
and Redis connection, not every downstream service.
