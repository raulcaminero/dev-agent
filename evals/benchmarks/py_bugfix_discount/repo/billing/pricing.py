def apply_discount(total: float, percent: float) -> float:
    """Apply a percentage discount to an order total."""
    return round(total + (total * (percent / 100.0)), 2)


def format_price(amount: float) -> str:
    return f"${amount:.2f}"
