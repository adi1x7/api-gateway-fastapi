"""Resolve upstream base URL from path using longest-prefix match."""

from __future__ import annotations


def resolve_backend(path: str, routes: dict[str, str], default: str) -> tuple[str, str]:
    """Return (backend_base_url, matched_prefix) for `path`. Longest prefix wins."""
    normalized = path if path.startswith("/") else f"/{path}"
    best_prefix = ""
    best_url = default.rstrip("/")
    for prefix, url in routes.items():
        p = prefix if prefix.startswith("/") else f"/{prefix}"
        if normalized == p or normalized.startswith(p + "/"):
            if len(p) > len(best_prefix):
                best_prefix = p
                best_url = url.rstrip("/")
    return best_url, best_prefix


def strip_prefix(path: str, prefix: str) -> str:
    """Remove matched route prefix from path for forwarding."""
    p = prefix if prefix.startswith("/") else f"/{prefix}"
    if not path.startswith("/"):
        path = f"/{path}"
    if p == "/":
        return path
    if path == p:
        return "/"
    if path.startswith(p + "/"):
        rest = path[len(p) :]
        return rest if rest.startswith("/") else f"/{rest}"
    return path
