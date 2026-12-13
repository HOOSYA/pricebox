import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from app.catalog.text import norm, search_text, translit
from app.core.security import TelegramAuthError, verify_login_widget, verify_webapp_init_data

BOT = "123456:TEST-token"


def make_init_data(user: dict, auth_date: int, token: str = BOT) -> str:
    fields = {"auth_date": str(auth_date), "query_id": "AAH", "user": json.dumps(user, separators=(",", ":")),
              "signature": "sig"}
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_webapp_valid():
    data = verify_webapp_init_data(make_init_data({"id": 42, "first_name": "Таня"}, int(time.time())), BOT, 86400)
    assert data["user"]["id"] == 42


def test_webapp_tampered():
    raw = make_init_data({"id": 42}, int(time.time())).replace("42", "43")
    with pytest.raises(TelegramAuthError):
        verify_webapp_init_data(raw, BOT, 86400)


def test_webapp_wrong_bot():
    with pytest.raises(TelegramAuthError):
        verify_webapp_init_data(make_init_data({"id": 1}, int(time.time()), "999:other"), BOT, 86400)


def test_webapp_expired():
    with pytest.raises(TelegramAuthError):
        verify_webapp_init_data(make_init_data({"id": 1}, int(time.time()) - 90000), BOT, 86400)


def test_login_widget():
    d = {"id": 7, "first_name": "A", "auth_date": int(time.time())}
    dcs = "\n".join(f"{k}={d[k]}" for k in sorted(d))
    d["hash"] = hmac.new(hashlib.sha256(BOT.encode()).digest(), dcs.encode(), hashlib.sha256).hexdigest()
    assert verify_login_widget(dict(d), BOT, 86400)["id"] == 7
    d["id"] = 8
    with pytest.raises(TelegramAuthError):
        verify_login_widget(d, BOT, 86400)


def test_text_norm():
    assert norm("Роза  кустовая RED PIANO, 50см") == "роза кустовая red piano 50см"
    assert norm("MAYRA´S RED") == "mayras red"
    assert translit("red piano") == "ред пиано"
    assert "ред пиано" in search_text("RED PIANO")
