from security.tokens import parse_token


def authorize(headers: dict) -> int:
    token = headers.get("Authorization", "")
    try:
        parse_token(token)
        return 200
    except ValueError:
        return 403
