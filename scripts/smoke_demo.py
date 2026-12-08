"""Verify a running gateway against both real services; creates one demo invoice."""

import argparse
import os
import sys
from uuid import UUID, uuid4

import httpx


class SmokeFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise SmokeFailure(message)


def check_response(response, status):
    require(
        response.status_code == status,
        f"{response.request.method} {response.request.url.path}: expected {status}, got {response.status_code}",
    )
    if response.request.url.path.startswith("/v1/"):
        try:
            valid = UUID(response.headers.get("x-correlation-id", "")).version == 4
        except ValueError:
            valid = False
        require(valid, "Missing or invalid correlation ID")
        require("x-ratelimit-remaining" in response.headers, "Missing quota headers")
    return response.json()


def verify_stack(client: httpx.Client):
    """Five admitted API calls; client supplies base URL and the API-key header."""
    check_response(client.get("/ready"), 200)
    first = client.get("/v1/catalog/items")
    items = check_response(first, 200)
    require(isinstance(items, list) and bool(items), "Catalog must contain demo items")
    require(
        all(
            isinstance(item, dict)
            and "item_id" in item
            and "unit_price" in item
            and "internal_cost_code" not in item
            and "supplier_secret" not in item
            for item in items
        ),
        "Catalog response was not correctly masked",
    )
    cached = client.get("/v1/catalog/items")
    require(
        check_response(cached, 200) == items and cached.headers.get("x-cache") == "HIT",
        "GET cache did not replay",
    )
    require(
        first.headers["x-correlation-id"] != cached.headers["x-correlation-id"],
        "Correlation ID was cached",
    )

    user_id = uuid4().int % (2**62) + 1
    payload = {"user_id": user_id, "amount_inr": 500.25}
    headers = {"Idempotency-Key": str(uuid4())}
    first_charge = client.post("/v1/billing/charge", json=payload, headers=headers)
    charge = check_response(first_charge, 201)
    require(
        charge.get("userId") == user_id and charge.get("amountInr") == 500.25,
        "Billing did not receive the renamed request fields",
    )
    replay = client.post("/v1/billing/charge", json=payload, headers=headers)
    require(
        check_response(replay, 201) == charge
        and replay.headers.get("x-idempotent-replay") == "true",
        "Idempotency did not replay the original charge",
    )
    invoices = check_response(client.get(f"/v1/billing/invoices/{user_id}"), 200)
    require(
        len(invoices) == 1 and invoices[0]["transactionId"] == charge["transactionId"],
        "Expected exactly one persisted invoice",
    )
    return {
        "user_id": user_id,
        "transaction_id": charge["transactionId"],
        "catalog_items": len(items),
    }


def run_smoke(gateway_url, api_key):
    with httpx.Client(
        base_url=gateway_url, headers={"X-API-Key": api_key}, timeout=40, trust_env=False
    ) as client:
        result = verify_stack(client)
    print(
        "PASS: gateway readiness, catalog masking/cache, Java request rename, idempotency and invoice persistence"
    )
    print(
        f"Demo invoice retained: userId={result['user_id']}, transactionId={result['transaction_id']}"
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8000")
    parser.add_argument("--api-key", default=os.getenv("DEMO_API_KEY"))
    args = parser.parse_args()
    if not args.api_key:
        parser.error("Set DEMO_API_KEY or supply --api-key")
    try:
        run_smoke(args.gateway_url, args.api_key)
    except (SmokeFailure, httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        print(
            f"Smoke check failed ({type(error).__name__}). Check service health and the key's remaining quota.",
            file=sys.stderr,
        )
        if isinstance(error, SmokeFailure):
            print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
