"""Ключи платных модулей: проверка подписи без связи с сервером издателя.

Ключ — «PB1.<данные>.<подпись>»: данные (JSON) подписаны закрытым ключом издателя (Ed25519). Закрытый ключ
хранится только у издателя, на его компьютере, — его нет ни в коде, ни на серверах. Здесь только открытые ключи:
ими подпись можно проверить, но нельзя создать. Ключи выпускает tools/license_tool.py.

Данные ключа: {"v": 1, "id": "…", "to": "Компания", "modules": ["onec"], "install": "ID установки" | "*",
"exp": "2027-12-31" | null}. install привязывает ключ к одной установке (ID — в Настройки → Модули).
"""
import base64
import json
import secrets
from datetime import date
from functools import lru_cache

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PREFIX = "PB1"
# Открытые ключи издателя (base64, 32 байта). Новый ключ добавляют в список, старые оставляют —
# выданные ими лицензии продолжают работать.
PUBLIC_KEYS: list[str] = []


class LicenseError(ValueError):
    pass


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@lru_cache(maxsize=256)
def _decode(key: str, keys: tuple[str, ...]) -> dict:
    parts = key.strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("Это не ключ модуля — проверьте, что скопировали его целиком")
    try:
        body, sig = _b64d(parts[1]), _b64d(parts[2])
    except (ValueError, TypeError):
        raise LicenseError("Ключ повреждён — скопируйте его заново") from None
    for pub in keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(pub)).verify(sig, body)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise LicenseError("Ключ не подходит: подпись не прошла проверку")
    try:
        data = json.loads(body)
    except ValueError:
        raise LicenseError("Ключ повреждён — скопируйте его заново") from None
    if data.get("v") != 1 or not isinstance(data.get("modules"), list):
        raise LicenseError("Ключ для другой версии системы — обновите систему")
    return data


def decode(key: str) -> dict:
    """Данные ключа, если подпись верна (срок и установку не проверяет)."""
    return _decode(key.strip(), tuple(PUBLIC_KEYS))


def check(key: str, install: str, today: date | None = None) -> dict:
    """Ключ действует для этой установки и не истёк — иначе LicenseError с понятной причиной."""
    data = decode(key)
    if data.get("install") not in ("*", install):
        raise LicenseError("Ключ выдан для другой установки — пришлите издателю ID этой установки")
    exp = data.get("exp")
    if exp and date.fromisoformat(exp) < (today or date.today()):
        raise LicenseError(f"Срок ключа истёк {date.fromisoformat(exp).strftime('%d.%m.%Y')}")
    return data


def install_id(tenant) -> str | None:
    return ((tenant.settings or {}).get("install_id")) if tenant else None


def ensure_install_id(tenant) -> str:
    """ID установки — случайный, создаётся один раз; по нему издатель привязывает ключ."""
    from sqlalchemy.orm.attributes import flag_modified

    if not install_id(tenant):
        tenant.settings = {**(tenant.settings or {}), "install_id": secrets.token_hex(6).upper()}
        flag_modified(tenant, "settings")
    return tenant.settings["install_id"]


def valid(tenant) -> list[dict]:
    """Действующие ключи компании: [{id, to, modules, exp}]."""
    out = []
    inst = install_id(tenant)
    for key in ((tenant.settings or {}).get("licenses") or []) if tenant else []:
        try:
            d = check(key, inst or "")
        except LicenseError:
            continue
        out.append({"id": d.get("id"), "to": d.get("to"), "modules": d["modules"], "exp": d.get("exp")})
    return out


def allows(tenant, module: str) -> bool:
    return any(module in d["modules"] for d in valid(tenant))
