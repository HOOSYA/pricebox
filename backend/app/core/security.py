import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(hashed: str, password: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def expires_in(**kw) -> datetime:
    return utcnow() + timedelta(**kw)


class TelegramAuthError(ValueError):
    pass


def verify_webapp_init_data(init_data: str, bot_token: str, max_age: int) -> dict:
    """Проверка initData Telegram Mini App (core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app)."""
    if not bot_token:
        raise TelegramAuthError("Telegram bot is not configured")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=False))
    received = pairs.pop("hash", None)
    if not received:
        raise TelegramAuthError("hash missing")
    # Поле signature (Ed25519) остаётся в data_check_string: исключается только hash
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise TelegramAuthError("bad signature")
    auth_date = int(pairs.get("auth_date", "0"))
    if max_age and time.time() - auth_date > max_age:
        raise TelegramAuthError("initData expired")
    user = json.loads(pairs.get("user", "{}"))
    if not user.get("id"):
        raise TelegramAuthError("user missing")
    return {"user": user, "auth_date": auth_date, "query_id": pairs.get("query_id")}


def verify_login_widget(data: dict, bot_token: str, max_age: int) -> dict:
    """Проверка данных Telegram Login Widget (core.telegram.org/widgets/login#checking-authorization)."""
    if not bot_token:
        raise TelegramAuthError("Telegram bot is not configured")
    data = {k: v for k, v in data.items() if v is not None}
    received = str(data.pop("hash", ""))
    data_check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hashlib.sha256(bot_token.encode()).digest()
    calc = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not received or not hmac.compare_digest(calc, received):
        raise TelegramAuthError("bad signature")
    if max_age and time.time() - int(data.get("auth_date", 0)) > max_age:
        raise TelegramAuthError("auth expired")
    return data
