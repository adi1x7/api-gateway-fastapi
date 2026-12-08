"""Compatibility entry point; new code lives in gateway.app."""

from gateway.app.main import app, create_app

__all__ = ["app", "create_app"]
