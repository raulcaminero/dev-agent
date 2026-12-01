import pytest
from security.tokens import TokenExpiredError, create_token, parse_token
from middleware.auth import authorize


def test_valid_and_expired_tokens():
    tok = create_token("u42", exp_ts=2000)
    data = parse_token(tok, now=1500)
    assert data["user_id"] == "u42"

    with pytest.raises(TokenExpiredError):
        parse_token(tok, now=2000)

    with pytest.raises(TokenExpiredError):
        parse_token(tok, now=2500)

    with pytest.raises(ValueError):
        parse_token("bad-token", now=1500)


def test_middleware_status_codes():
    tok = create_token("alice", exp_ts=5000)
    assert authorize({"Authorization": f"Bearer {tok}"}, now=4000) == 200
    assert authorize({"Authorization": tok}, now=4000) == 200
    assert authorize({"Authorization": f"Bearer {tok}"}, now=5001) == 401
    assert authorize({"Authorization": "Bearer malformed"}, now=4000) == 403
    assert authorize({}, now=4000) == 403
