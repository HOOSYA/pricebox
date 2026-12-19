"""Push в приложение iPhone напрямую через Apple (APNs, HTTP/2, вход по ключу .p8).

Ключ APNs создаёт владелец аккаунта Apple Developer (Certificates, IDs & Profiles → Keys → Apple Push Notifications
service) и загружает в админке (Настройки → Подключения → Уведомления в приложении) вместе с Key ID и Team ID.
Хранится зашифрованным (SECRETS_KEY) в настройках основного магазина и наружу не отдаётся.
Токен устройства хранится в push_subscriptions с endpoint "apns:<hex>".
"""
import base64
import json
import logging
import re
import time

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app.core import integrations

log = logging.getLogger("push")
PREFIX = "apns:"
BUNDLE_ID = "ru.tsvetomaniaopt.app"
HOSTS = ("https://api.push.apple.com", "https://api.sandbox.push.apple.com")
_jwt_cache: dict[str, tuple[float, str]] = {}


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def parse_key(p8: str, key_id: str, team_id: str, bundle_id: str | None = None) -> dict:
    """Проверяет ключ .p8 и идентификаторы. Ошибка — ValueError с понятным текстом."""
    key_id, team_id = (key_id or "").strip().upper(), (team_id or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{10}", key_id):
        raise ValueError("Key ID — 10 латинских букв и цифр (виден рядом с ключом в Apple Developer)")
    if not re.fullmatch(r"[A-Z0-9]{10}", team_id):
        raise ValueError("Team ID — 10 латинских букв и цифр (Apple Developer → Membership)")
    try:
        key = serialization.load_pem_private_key(p8.strip().encode(), None)
    except Exception:  # noqa: BLE001
        raise ValueError("Это не ключ .p8 — загрузите файл AuthKey_….p8 целиком") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise ValueError("Нужен ключ APNs (.p8) из раздела Keys в Apple Developer")
    bundle = (bundle_id or BUNDLE_ID).strip()
    if not re.fullmatch(r"[A-Za-z0-9.\-]{3,155}", bundle):
        raise ValueError("Неверный Bundle ID")
    return {"p8": p8.strip(), "key_id": key_id, "team_id": team_id, "bundle_id": bundle}


async def account() -> dict | None:
    st = (await integrations._stored()).get("apns") or {}
    if not st.get("key"):
        return None
    try:
        d = json.loads(integrations.decrypt(st["key"]) or "{}")
        return parse_key(d["p8"], d["key_id"], d["team_id"], d.get("bundle_id"))
    except (ValueError, KeyError):
        return None


def _jwt(acc: dict) -> str:
    """Токен для APNs живёт до часа; Apple просит не обновлять его чаще раза в 20 минут."""
    ck = acc["key_id"] + acc["team_id"]
    hit = _jwt_cache.get(ck)
    if hit and time.time() - hit[0] < 40 * 60:
        return hit[1]
    head = _b64u(json.dumps({"alg": "ES256", "kid": acc["key_id"]}).encode())
    body = _b64u(json.dumps({"iss": acc["team_id"], "iat": int(time.time())}).encode())
    key = serialization.load_pem_private_key(acc["p8"].encode(), None)
    r, s = decode_dss_signature(key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    tok = f"{head}.{body}.{_b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    _jwt_cache[ck] = (time.time(), tok)
    return tok


async def send(subs: list, data: dict) -> tuple[int, list, list]:
    """Отправить уведомление на iPhone. → (отправлено, отозванные подписки, ошибочные подписки).
    Сначала боевой сервер Apple (TestFlight, App Store), при «чужом» токене — тестовый (сборка из Xcode)."""
    acc = await account()
    if not acc:
        return 0, [], []
    payload = {"aps": {"alert": {"title": data["title"], "body": data["body"]}, "sound": "default"},
               "url": data.get("url") or "/"}
    sent, gone, bad = 0, [], []
    headers = {"authorization": f"bearer {_jwt(acc)}", "apns-topic": acc["bundle_id"], "apns-push-type": "alert",
               "apns-priority": "10", "apns-expiration": str(int(time.time()) + 86400)}
    async with httpx.AsyncClient(http2=True, timeout=10) as client:
        for s in subs:
            token = s.endpoint[len(PREFIX):]
            for host in HOSTS:
                try:
                    res = await client.post(f"{host}/3/device/{token}", json=payload, headers=headers)
                except Exception as e:  # noqa: BLE001
                    log.info("apns не отправлен: %s", e)
                    bad.append(s)
                    break
                if res.status_code == 200:
                    sent += 1
                    break
                reason = (res.json() if res.content else {}).get("reason", "")
                if reason == "BadDeviceToken" and host == HOSTS[0]:
                    continue  # токен тестовой сборки — пробуем тестовый сервер
                if res.status_code == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"):
                    gone.append(s)
                else:
                    log.info("apns: ответ %s %s", res.status_code, reason)
                    bad.append(s)
                break
    return sent, gone, bad
