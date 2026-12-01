from services.rate_limiter import RateLimiter


def test_rate_limiter_exists():
    rl = RateLimiter(max_requests=2, window_seconds=10.0)
    assert rl.max_requests == 2
