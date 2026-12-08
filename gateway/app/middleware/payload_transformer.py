"""JSON transformations with exact decimal numbers and collision detection."""

import json
from decimal import Decimal

from gateway.app.core.proxy_errors import ProxyError


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("Nonfinite JSON number")


def decode_json(body: bytes):
    return json.loads(
        body, object_pairs_hook=_pairs, parse_float=Decimal, parse_constant=_invalid_constant
    )


def encode_json(value, depth: int = 0) -> bytes:
    """Decimal emits a JSON number, never a quoted string or a rounded float."""
    if depth > 64:
        raise ValueError("JSON nesting exceeds 64 levels")
    if isinstance(value, dict):
        parts = [
            json.dumps(k, ensure_ascii=True).encode() + b":" + encode_json(v, depth + 1)
            for k, v in value.items()
        ]
        return b"{" + b",".join(parts) + b"}"
    if isinstance(value, list):
        return b"[" + b",".join(encode_json(v, depth + 1) for v in value) + b"]"
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Nonfinite JSON number")
        return str(value).encode("ascii")
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()


def is_json(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
    )


def rename_request(
    body: bytes, rules: dict[str, str], content_type: str, encoding: str = "identity"
) -> bytes:
    if not rules or not body:
        return body
    if not is_json(content_type) or encoding.lower() != "identity":
        raise ProxyError(415, "json_required", "Request transformation requires uncompressed JSON")
    try:
        document = decode_json(body)
        if not isinstance(document, dict):
            raise ValueError("Request must be a JSON object")
        renamed = {}
        for name, value in document.items():
            target = rules.get(name, name)
            if target in renamed:
                raise ValueError("Renamed request fields collide")
            renamed[target] = value
        return encode_json(renamed)
    except (ValueError, RecursionError, UnicodeError) as error:
        raise ProxyError(
            400, "invalid_json", "Invalid JSON or conflicting request fields"
        ) from error


def _mask(value, names: set[str], depth: int = 0):
    if depth > 64:
        raise ValueError("JSON nesting exceeds 64 levels")
    if isinstance(value, dict):
        return {
            name: _mask(child, names, depth + 1)
            for name, child in value.items()
            if name not in names
        }
    if isinstance(value, list):
        return [_mask(child, names, depth + 1) for child in value]
    return value


def mask_response(body: bytes, names: list[str], content_type: str) -> bytes:
    if not names or not body:
        return body
    if not is_json(content_type):
        raise ProxyError(
            502, "invalid_upstream_payload", "Upstream response cannot be safely masked"
        )
    try:
        return encode_json(_mask(decode_json(body), set(names)))
    except (ValueError, RecursionError, UnicodeError) as error:
        raise ProxyError(
            502, "invalid_upstream_payload", "Upstream response cannot be safely masked"
        ) from error
