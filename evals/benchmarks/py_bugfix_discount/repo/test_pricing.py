from billing.pricing import format_price


def test_format_price():
    assert format_price(19.5) == "$19.50"
