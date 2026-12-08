# Python catalog service

A standalone FastAPI service with deterministic demo inventory. Responses use
snake_case and deliberately include `internal_cost_code` and `supplier_secret`
so the gateway can demonstrate response field masking. Their values are fictional.

## Run from the repository root (Windows CMD)

The root virtual environment already contains the required FastAPI dependencies:

```bat
.\.venv\Scripts\python.exe -m uvicorn catalog.main:app --app-dir services\catalog-python --host 127.0.0.1 --port 8001
```

The catalog uses port 8001 locally, leaving 8000 for the gateway. Its multi-stage
container image listens internally on port 8000 and runs as a non-root user.
The root Compose stack uses `http://catalog-python:8000` without publishing a host
port; see the root README for complete startup, seeding and verification.
The service requires neither PostgreSQL nor Redis.

For a separate environment, install `services/catalog-python/requirements.txt`;
use `requirements-dev.txt` for its test dependencies.

In another CMD window:

```bat
curl http://127.0.0.1:8001/health
curl http://127.0.0.1:8001/items
curl http://127.0.0.1:8001/items/2
curl "http://127.0.0.1:8001/search?q=keyboard"
curl "http://127.0.0.1:8001/items?limit=1&offset=1"
```

## API contract

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Returns `{"status":"ok","service":"catalog-python"}` |
| `GET /items` | Returns an array of catalog items |
| `GET /items/{id}` | Returns one item; unknown positive IDs return 404 |
| `GET /search?q=...` | Case-insensitive substring search over name and description |

Both list endpoints accept `limit` (1–100, default 100) and `offset` (nonnegative,
default 0). Search requires 1–100 characters, strips surrounding whitespace and
rejects blank queries. Empty results return `[]`. Invalid IDs or query parameters
return 422. Search does not match the internal fields.

Example item response:

```json
{
  "item_id": 2,
  "name": "Wireless Mouse",
  "description": "Compact mouse with a USB receiver",
  "unit_price": 799.5,
  "internal_cost_code": "DEMO-COST-MS-02",
  "supplier_secret": "demo-supplier-mouse"
}
```

Prices are stored as `Decimal` and serialized as JSON numbers. Inventory is
read-only and recreated from fixtures on startup; there is no catalog database.
This is an internal downstream service: direct calls expose the masking-demo
fields. The managed gateway removes those fields when the seeded catalog route
is used.

## Tests

```bat
.\.venv\Scripts\python.exe -m pytest -q services\catalog-python\tests
```

The 18 async tests exercise the FastAPI application via HTTPX ASGI transport:
health, response contracts, numeric prices, item lookup, search, internal fields,
pagination and invalid inputs. They also run with the root `python -m pytest -q`.
