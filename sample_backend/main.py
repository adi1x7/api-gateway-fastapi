"""Minimal sample backend service for local testing and docker-compose."""

from __future__ import annotations

from fastapi import FastAPI, Request

app = FastAPI(title="Sample Backend", version="0.1.0")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "backend-ok"}


@app.api_route("/echo/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def echo(path: str, request: Request) -> dict:
    body = await request.body()
    return {
        "path": f"/echo/{path}",
        "method": request.method,
        "query": dict(request.query_params),
        "headers": {k: v for k, v in request.headers.items() if k.lower() != "host"},
        "body": body.decode("utf-8") if body else "",
    }


@app.get("/api/v1/items/{item_id}")
async def get_item(item_id: str) -> dict[str, str]:
    return {"item_id": item_id, "source": "sample-backend"}
