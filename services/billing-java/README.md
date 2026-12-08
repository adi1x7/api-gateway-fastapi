# Java billing service

Framework-free Java 17+ service using the JDK `HttpServer`, HikariCP, PostgreSQL
JDBC and Jackson for JSON. Maven compiles with `--release 17`; a newer JDK can
build it. No Spring dependencies are used.

## Run from the repository root (Windows CMD)

Configure the root `.env` using the [quick start](../../README.md#quick-start),
then start PostgreSQL. Compose needs the configured JWT secret even when starting
only a database service:

```bat
docker compose up -d --wait postgres redis

set "BILLING_DB_URL=jdbc:postgresql://127.0.0.1:5432/gateway"
set "BILLING_DB_USER=gateway"
set "BILLING_DB_PASSWORD=gateway"
set "BILLING_PORT=8081"
mvn -f services\billing-java\pom.xml compile exec:java
```

Use your configured database password if it differs from the development default.
The service creates `billing_ledger` and its lookup index at startup. Existing
records are preserved. A transaction-scoped advisory lock serializes first startup.
This initializes a new table; it is not a migration mechanism for existing schemas.

Open another CMD window for requests:

```bat
curl.exe http://127.0.0.1:8081/health
curl.exe -X POST http://127.0.0.1:8081/charge -H "Content-Type: application/json" -d "{\"userId\":1,\"amountInr\":500.25}"
curl.exe http://127.0.0.1:8081/invoices/1
curl.exe "http://127.0.0.1:8081/invoices/1?limit=10&offset=0"
```

`mvn package` produces a thin JAR; use `mvn compile exec:java` to run with its
dependencies. The multi-stage Dockerfile builds and tests with JDK 17, copies
runtime dependency JARs, and runs on a JRE as a non-root user. The root Compose
stack includes billing at internal address `http://billing-java:8080`, with a
JRE-only health probe. See the root README for complete startup and demo seeding.

## API contract

| Endpoint | Success | Behavior |
| --- | --- | --- |
| `GET /health` | 200 | Checks a database connection; returns `status` and `service` |
| `POST /charge` | 201 | Atomically inserts a ledger entry and returns the committed invoice |
| `GET /invoices/{userId}` | 200 | Returns an array for that user, or `[]` |

Charge input uses **camelCase**, exactly `userId` and `amountInr`. `userId` must be
a positive signed 64-bit integer. `amountInr` must be a JSON number between 0.01
and 999999999999.99, exactly representable with two decimal places. Numeric strings,
snake_case names, extra fields, duplicate JSON keys and trailing JSON are rejected.

Example response (the ID and timestamp are generated):

```json
{
  "transactionId": "f42dba3a-2996-4a13-9130-091cb771128e",
  "userId": 1,
  "amountInr": 500.25,
  "createdAt": "2026-01-01T00:00:00Z"
}
```

Money uses `BigDecimal` and `NUMERIC(14,2)`. Amounts are never rounded to fit.
A response is successful only after JDBC `commit()` succeeds. Failures roll back;
database errors return 503 without exposing SQL or connection details. Request
bodies are limited to 16 KiB. Invalid input returns 400; unsupported content types
return 415; wrong methods return 405 with `Allow`; unknown endpoints return 404.
Billing responses carry `Cache-Control: no-store`.

Invoice pagination defaults to `limit=100&offset=0`; limit is 1–1000, and offset
is nonnegative. Rows are ordered by creation time and transaction ID.

This service records demo ledger entries, not payments through a financial
provider. Repeating a direct charge creates another entry; managed gateway calls
can use the implemented idempotency guard. `userId` is a billing-domain identifier, independent of the
portal developer ID. The service is intended as an internal upstream; it has no
standalone user authentication and binds to IPv4 loopback by default.

## Configuration

| Variable | Default |
| --- | --- |
| `BILLING_HOST` | `127.0.0.1` (set `0.0.0.0` inside a container) |
| `BILLING_PORT` | `8080` |
| `BILLING_DB_URL` | `jdbc:postgresql://127.0.0.1:5432/gateway` |
| `BILLING_DB_USER` | `gateway` |
| `BILLING_DB_PASSWORD` | `gateway` (development only) |

The Java service reads process environment variables, not the root `.env` file.
Use a JDBC URL, not the gateway's `postgresql+asyncpg://` URL. Connection pooling
uses at most eight connections; SQL operations and connection acquisition have
timeouts. Shutdown closes the HTTP server, executor and database pool.

## Tests

JUnit 5 tests cover strict JSON, money precision, HTTP routing, validation,
pagination and failure responses. The HTTP tests bind an ephemeral loopback port.

```bat
mvn -f services\billing-java\pom.xml test
```

The default run skips four PostgreSQL integration tests. To include those tests:

```bat
set "TEST_BILLING_DB_URL=jdbc:postgresql://127.0.0.1:5432/gateway"
set "TEST_BILLING_DB_USER=gateway"
set "TEST_BILLING_DB_PASSWORD=gateway"
mvn -f services\billing-java\pom.xml -Pintegration test
```

Integration tests verify persistence across repository recreation, repeatable
initialization, concurrent charges, HTTP-to-database behavior, and rollback when
a deferred PostgreSQL trigger fails at commit. Each test creates and removes its
own random schema. They never drop a database or truncate application tables.
Selecting `-Pintegration` without `TEST_BILLING_DB_URL` fails with setup guidance
instead of silently skipping persistence verification.

If `mvn` cannot find a JDK, set `JAVA_HOME` to an installed JDK 17+ directory.
Maven downloads missing dependencies on its first run.
