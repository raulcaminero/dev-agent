def create_token(user_id: str) -> str:
    return f"tok:{user_id}"


def parse_token(token: str) -> dict:
    if not token or not token.startswith("tok:"):
        raise ValueError("invalid token")
    return {"user_id": token.split(":", 1)[1]}
