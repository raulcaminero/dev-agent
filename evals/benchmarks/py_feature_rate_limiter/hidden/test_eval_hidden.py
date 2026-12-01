import pytest
from services.rate_limiter import RateLimiter


def test_rate_limiter_sliding_window():
    now = [100.0]
    rl = RateLimiter(max_requests=2, window_seconds=10.0, time_fn=lambda: now[0])

    assert rl.remaining("alice") == 2
    assert rl.allow("alice") is True
    assert rl.remaining("alice") == 1

    now[0] = 104.0
    assert rl.allow("alice") is True
    assert rl.remaining("alice") == 0

    # Blocked within window, must not consume slot or corrupt timestamps
    now[0] = 109.0
    assert rl.allow("alice") is False
    assert rl.remaining("alice") == 0

    # First request at t=100 expires at t=110.1
    now[0] = 110.1
    assert rl.remaining("alice") == 1
    assert rl.allow("alice") is True
    assert rl.allow("alice") is False

    # Other client is isolated
    assert rl.allow("bob") is True
    assert rl.remaining("bob") == 1


def test_rate_limiter_validation():
    with pytest.raises(ValueError):
        RateLimiter(max_requests=0, window_seconds=10.0)
    with pytest.raises(ValueError):
        RateLimiter(max_requests=5, window_seconds=0.0)
