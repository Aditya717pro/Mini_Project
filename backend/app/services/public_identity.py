import re
import secrets

PUBLIC_ID_PREFIX = "MDB-"
PUBLIC_ID_PATTERN = re.compile(r"^MDB-[0-9A-F]{8}$")


def generate_public_user_id() -> str:
    return f"{PUBLIC_ID_PREFIX}{secrets.token_hex(4).upper()}"


def normalize_public_user_id(value: str) -> str:
    return value.strip().upper()


def is_valid_public_user_id(value: str) -> bool:
    return bool(PUBLIC_ID_PATTERN.fullmatch(normalize_public_user_id(value)))
