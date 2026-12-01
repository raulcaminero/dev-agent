import pytest
from billing.pricing import apply_discount, format_price


def test_discount_subtraction():
    assert apply_discount(100.0, 20.0) == 80.0
    assert apply_discount(49.99, 10.0) == 44.99
    assert apply_discount(100.0, 0.0) == 100.0
    assert apply_discount(100.0, 100.0) == 0.0
    assert apply_discount(0.0, 25.0) == 0.0


def test_discount_validation():
    with pytest.raises(ValueError):
        apply_discount(-10.0, 10.0)
    with pytest.raises(ValueError):
        apply_discount(100.0, -5.0)
    with pytest.raises(ValueError):
        apply_discount(100.0, 101.0)


def test_format_still_works():
    assert format_price(0.0) == "$0.00"
