"""In-memory token bucket rate limiter (classic leaky/token bucket)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import Lock


@dataclass
class TokenBucket:
    """Token bucket with configurable refill rate and burst capacity."""

    rate: float
    capacity: float
    _tokens: float = field(init=False)
    _last: float = field(init=False)
    _lock: Lock = field(default_factory=Lock, repr=False)

    def __post_init__(self) -> None:
        if self.rate <= 0:
            raise ValueError("rate must be positive")
        if self.capacity <= 0:
            raise ValueError("capacity must be positive")
        self._tokens = float(self.capacity)
        self._last = time.monotonic()

    def _refill(self, now: float) -> None:
        elapsed = now - self._last
        self._last = now
        self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)

    def consume(self, tokens: float = 1.0) -> bool:
        """Try to consume `tokens` from the bucket. Returns True if allowed."""
        if tokens <= 0:
            return True
        with self._lock:
            now = time.monotonic()
            self._refill(now)
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False

    def peek_tokens(self) -> float:
        """Approximate current token count (for tests / debugging)."""
        with self._lock:
            self._refill(time.monotonic())
            return self._tokens
