import time
from typing import Callable


class RateLimiter:
    """Placeholder sliding-window rate limiter to be implemented."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: float,
        time_fn: Callable[[], float] = time.monotonic,
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.time_fn = time_fn

    def allow(self, client_id: str) -> bool:
        raise NotImplementedError

    def remaining(self, client_id: str) -> int:
        raise NotImplementedError
