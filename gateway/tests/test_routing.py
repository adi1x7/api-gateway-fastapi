"""Upstream routing helpers."""

from __future__ import annotations

from gateway.app.core.routing import resolve_backend, strip_prefix


def test_resolve_longest_prefix_wins():
    routes = {
        "/api/v1": "http://a",
        "/api/v1/users": "http://b",
    }
    url, prefix = resolve_backend("/api/v1/users/5", routes, "http://default")
    assert url == "http://b"
    assert prefix == "/api/v1/users"


def test_strip_prefix():
    assert strip_prefix("/api/v1/users/5", "/api/v1/users") == "/5"
    assert strip_prefix("/api/v1", "/api/v1") == "/"


def test_resolve_default():
    url, prefix = resolve_backend("/anything", {}, "http://default")
    assert url == "http://default"
    assert prefix == ""
