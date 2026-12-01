from middleware.auth import authorize


def test_missing_header_is_403():
    assert authorize({}) == 403
