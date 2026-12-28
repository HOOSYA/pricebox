"""Push в приложение Android (Firebase Cloud Messaging, HTTP v1).

Ключ сервисного аккаунта Firebase загружает разработчик в админке (Настройки → Подключения → Уведомления в приложении);
хранится зашифрованным (SECRETS_KEY) в настройках основного магазина и наружу не отдаётся.
Токен устройства хранится в push_subscriptions с endpoint "fcm:<токен>" (поля шифрования Web Push пустые).
"""
import base64
import json
import logging
import time

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.core import integrations
from app.core.deps import get_redis

log = logging.getLogger("push")
PREFIX = "fcm:"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def parse_account(raw: str) -> dict:
    """Проверяет JSON ключа сервисного аккаунта (скачивается в консоли Firebase). Ошибка — ValueError с понятным текстом."""
    try:
        d = json.loads(raw)
    except ValueError:
        raise ValueError("Это не JSON — загрузите файл ключа целиком") from None
    if not isinstance(d, dict) or d.get("type") != "service_account":
        raise ValueError("Нужен ключ сервисного аккаунта: Firebase → Настройки проекта → Сервисные аккаунты → "
                         "«Создать закрытый ключ»")
    for k in ("project_id", "client_email", "private_key"):
        if not d.get(k):
            raise ValueError(f"В ключе нет поля {k}")
    try:
        serialization.load_pem_private_key(d["private_key"].encode(), None)
    except Exception:  # noqa: BLE001
        raise ValueError("Закрытый ключ в файле повреждён") from None
    return {"type": "service_account", "project_id": d["project_id"], "client_email": d["client_email"], "private_key": d["private_key"],
            "token_uri": d.get("token_uri") or TOKEN_URL}


async def account() -> dict | None:
    st = (await integrations._stored()).get("fcm") or {}
    if not st.get("key"):
        return None
    raw = integrations.decrypt(st["key"])
    try:
        return parse_account(raw) if raw else None
    except ValueError:
        return None


async def _access_token(acc: dict, client: httpx.AsyncClient) -> str:
    r = get_redis()
    ck = f"fcm:access:{acc['client_email']}"
    cached = await r.get(ck)
    if cached:
        return cached.decode() if isinstance(cached, bytes) else cached
    now = int(time.time())
    head = _b64u(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    body = _b64u(json.dumps({"iss": acc["client_email"], "scope": SCOPE, "aud": acc["token_uri"],
                             "iat": now, "exp": now + 3600}).encode())
    key = serialization.load_pem_private_key(acc["private_key"].encode(), None)
    sig = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    res = await client.post(acc["token_uri"], data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{head}.{body}.{_b64u(sig)}"})
    if res.status_code != 200:
        raise RuntimeError(f"Google не выдал доступ ({res.status_code}): {res.text[:200]}")
    tok = res.json()["access_token"]
    await r.set(ck, tok, ex=50 * 60)
    return tok


async def send(subs: list, data: dict) -> tuple[int, list, list]:
    """Отправить уведомление на устройства. → (отправлено, отозванные подписки, ошибочные подписки)."""
    acc = await account()
    if not acc:
        return 0, [], []
    sent, gone, bad = 0, [], []
    async with httpx.AsyncClient(timeout=10) as client:
        token = await _access_token(acc, client)
        url = f"https://fcm.googleapis.com/v1/projects/{acc['project_id']}/messages:send"
        for s in subs:
            msg = {"token": s.endpoint[len(PREFIX):],
                   "notification": {"title": data["title"], "body": data["body"]},
                   "data": {"url": data.get("url") or "/"},
                   "android": {"priority": "high", "notification": {
                       "channel_id": "orders", "color": "#7A1230", "icon": "ic_stat_notify",
                       **({"tag": data["tag"]} if data.get("tag") else {}),  # новое по тому же заказу заменяет старое
                       "default_sound": True, "default_vibrate_timings": True}}}
            try:
                res = await client.post(url, json={"message": msg}, headers={"Authorization": f"Bearer {token}"})
            except Exception as e:  # noqa: BLE001
                log.info("fcm не отправлен: %s", type(e).__name__)
                bad.append(s)
                continue
            if res.status_code == 200:
                sent += 1
            elif res.status_code == 404 or "UNREGISTERED" in res.text or (
                    res.status_code == 400 and "registration token" in res.text.lower()):
                gone.append(s)  # приложение удалили или токен устарел
            else:
                log.info("fcm: ответ %s %s", res.status_code, res.text[:200])
                bad.append(s)
    return sent, gone, bad
