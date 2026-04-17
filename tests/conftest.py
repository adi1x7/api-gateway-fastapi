"""Shared fixtures."""

from __future__ import annotations

import pytest
from jose import jwt

from core.config import clear_settings_cache


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    clear_settings_cache()
    yield
    clear_settings_cache()


def mint_jwt(sub: str = "user-1", secret: str = "test-secret-key") -> str:
    return jwt.encode({"sub": sub}, secret, algorithm="HS256")
