"""Web Push: уведомления на телефон и компьютер без мессенджера (сайт, установленный как приложение).

Шифрование — RFC 8291 (aes128gcm), подпись сервера — VAPID (RFC 8292, ES256). Ключи VAPID создаются
при первом обращении и хранятся в настройках компании; закрытый ключ — зашифрованным (SECRETS_KEY).
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm.attributes import flag_modified

from app.core import integrations
from app.core.config import settings
from app.core.deps import DB, CurrentTenant, OptCustomer, get_redis
from app.models import PushSubscription, Tenant
from app.notify import apns, fcm

log = logging.getLogger("push")
router = APIRouter(prefix="/api/push", tags=["push"])
MAX_PER_CUSTOMER = 10


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pub_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def vapid(tenant: Tenant) -> tuple[ec.EllipticCurvePrivateKey, str] | None:
    """(закрытый ключ, открытый ключ base64url). Создаёт пару при первом вызове (нужен commit снаружи)."""
    st = (tenant.settings or {}).get("push_vapid") or {}
    try:
        if st.get("private"):
            priv = serialization.load_pem_private_key(integrations.decrypt(st["private"]).encode(), None)
            return priv, st["public"]
    except Exception:  # noqa: BLE001 — сменили SECRETS_KEY: подписки придётся оформить заново
        log.warning("ключ VAPID не расшифровался — создаём новый")
    priv = ec.generate_private_key(ec.SECP256R1())
    pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
    pub = b64u(_pub_bytes(priv.public_key()))
    tenant.settings = {**(tenant.settings or {}), "push_vapid": {"public": pub, "private": integrations.encrypt(pem)}}
    flag_modified(tenant, "settings")
    return priv, pub


def _jwt(priv: ec.EllipticCurvePrivateKey, endpoint: str) -> str:
    u = urlsplit(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    sub = settings.public_url.rstrip("/") if settings.public_url.startswith("https://") else "https://localhost"
    body = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": sub}).encode())
    r, s = decode_dss_signature(priv.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"{head}.{body}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(payload: bytes, p256dh: str, auth: str) -> bytes:
    """RFC 8291: тело запроса aes128gcm (заголовок с солью и открытым ключом сервера + шифротекст)."""
    ua_pub = unb64u(p256dh)
    secret = unb64u(auth)
    eph = ec.generate_private_key(ec.SECP256R1())
    as_pub = _pub_bytes(eph.public_key())
    shared = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    prk_key = _hmac(secret, shared)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")[:32]
    salt = os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(as_pub)]) + as_pub + ct


async def _post(client: httpx.AsyncClient, sub: PushSubscription, priv, pub: str, data: dict) -> int:
    body = encrypt(json.dumps(data, ensure_ascii=False).encode(), sub.p256dh, sub.auth)
    r = await client.post(sub.endpoint, content=body, headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": "86400",
        "Urgency": "high", "Authorization": f"vapid t={_jwt(priv, sub.endpoint)}, k={pub}"})
    return r.status_code


def plain(html: str) -> str:
    t = re.sub(r"<[^>]+>", "", html or "")
    return t.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&amp;", "&").strip()


# Эмодзи и пиктограммы: в Telegram они к месту, в уведомлении телефона — лишний шум рядом с иконкой приложения
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\u2300-\u23FF\uFE0F\u200D]+")


def clean(text: str) -> str:
    """Текст для уведомления: без HTML, эмодзи и служебных подсказок бота, без лишних пустых строк."""
    t = _EMOJI.sub("", plain(text))
    t = re.sub(r"\n*Ответьте на это сообщение \(Reply\).*$", "", t, flags=re.S)
    t = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in t.split("\n"))
    return re.sub(r"\n\s*\n+", "\n", t).strip(" \n·:")


def short(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip(" ,.;:—-") + "…"


def compose(text_html: str, push: tuple[str, str] | None, fallback_title: str) -> tuple[str, str]:
    """Заголовок и текст уведомления: свои короткие (push, обычный текст без HTML — эмодзи из сообщения клиента
    не трогаем) или из текста сообщения бота без эмодзи и разметки."""
    if push:
        title = " ".join((push[0] or "").split())
        body = re.sub(r"\n\s*\n+", "\n", (push[1] or "").strip())
    else:
        lines = clean(text_html).split("\n", 1)
        title, body = lines[0], (lines[1] if len(lines) > 1 else "")
    return short(title or fallback_title, 80), short(body.replace("\n", " · ") if not push else body, 300)


async def send_customer(db, tenant_id: int, customer_id: int, key: str, text_html: str, url: str | None = None,
                        push: tuple[str, str] | None = None) -> int:
    """Push на все устройства клиента. key — защита от повторной отправки (повтор задачи очереди).
    push — (заголовок, текст) для телефона; без него берётся текст сообщения бота без эмодзи и разметки."""
    subs = (await db.execute(select(PushSubscription).where(PushSubscription.customer_id == customer_id))).scalars().all()
    return await _deliver(db, tenant_id, list(subs), key, text_html, url, push, thread_tag(key, customer_id))


async def _deliver(db, tenant_id: int, subs: list, key: str, text_html: str, url: str | None,
                   push: tuple[str, str] | None, tag: str) -> int:
    """Отправка на устройства: приложения (Firebase, Apple) и браузеры (Web Push). → сколько устройств получили."""
    if not subs:
        return 0
    rkey = f"push:{key}"
    r = get_redis()
    if not await r.set(rkey, "-", nx=True, ex=7 * 86400):
        prev = await r.get(rkey)  # повтор задачи: сколько устройств получили в прошлый раз
        try:
            return int(prev)
        except (TypeError, ValueError):
            return 0
    tenant = await db.get(Tenant, tenant_id)
    title, body = compose(text_html, push, tenant.title)
    data = {"title": title, "body": body, "url": url or "/", "tag": tag}
    sent = 0
    errors = 0
    web = [s for s in subs if not s.endpoint.startswith((fcm.PREFIX, apns.PREFIX)) and push_host_ok(s.endpoint)]
    for mod in (fcm, apns):  # приложения Android (Firebase) и iPhone (Apple)
        native = [s for s in subs if s.endpoint.startswith(mod.PREFIX)]
        if not native:
            continue
        try:
            n, gone, bad = await mod.send(native, data)
            sent += n
            for s in gone:
                await db.delete(s)
            for s in bad:
                s.failed += 1
            errors += len(bad)
        except Exception as e:  # noqa: BLE001
            errors += 1
            log.info("%s: %s", mod.__name__, e)
    keys = vapid(tenant) if web else None
    if keys:
        priv, pub = keys
        async with httpx.AsyncClient(timeout=10) as client:
            for s in web:
                try:
                    code = await _post(client, s, priv, pub, data)
                except Exception as e:  # noqa: BLE001
                    log.info("push не отправлен: %s", type(e).__name__)
                    s.failed += 1
                    errors += 1
                    continue
                if code in (404, 410):  # подписку отозвали — забываем устройство
                    await db.delete(s)
                elif code >= 400:
                    s.failed += 1
                    errors += code == 429 or code >= 500
                    log.info("push: ответ %s", code)
                else:
                    sent += 1
                    s.failed = 0
    await db.commit()
    if sent == 0 and errors:
        await r.delete(rkey)  # временный сбой: при повторе задачи попробуем снова
    else:
        await r.set(rkey, str(sent), ex=7 * 86400)
    return sent


def thread_tag(key: str, customer_id: int) -> str:
    """Тег уведомления на телефоне: новое уведомление того же заказа (или чата) заменяет старое,
    а разные заказы не затирают друг друга. key: t<магазин>:order:<id>:… | t<магазин>:chat:<id>:… | access:…"""
    parts = key.split(":")
    if parts and parts[0] == "staff":
        parts = parts[1:]
    for i, p in enumerate(parts[:-1]):
        if p == "order" and parts[i + 1].isdigit():
            return f"order:{parts[i + 1]}"
    if "chat" in parts:
        return f"chat:{customer_id}"
    return f"{parts[0] if parts else 'n'}:{customer_id}"


async def send_staff(db, telegram_id: str, key: str, text_html: str, url: str | None = None,
                     push: tuple[str, str] | None = None, tenant_id: int | None = None) -> int:
    """Push сотруднику (уведомление, которое ушло ему в Telegram): на устройства его аккаунта — приложение и сайт."""
    from app.models import StaffUser

    if not str(telegram_id).isdigit():
        return 0  # общий чат/группа из настроек — не сотрудник
    conds = [StaffUser.telegram_id == int(telegram_id), StaffUser.is_active.is_(True)]
    if tenant_id:  # один и тот же Telegram может быть сотрудником в разных магазинах
        conds.append(StaffUser.tenant_id == tenant_id)
    st = (await db.execute(select(StaffUser).where(*conds))).scalars().first()
    if not st:
        return 0
    return await send_staff_user(db, st, key, text_html, url, push)


def staff_subs_query(st):
    """Устройства сотрудника: подписанные из управления (staff_user_id) и устройства его аккаунта сайта."""
    from sqlalchemy import or_

    conds = [PushSubscription.staff_user_id == st.id]
    if st.customer_id:
        conds.append(PushSubscription.customer_id == st.customer_id)
    return select(PushSubscription).where(or_(*conds))


async def send_staff_user(db, st, key: str, text_html: str, url: str | None = None,
                          push: tuple[str, str] | None = None, tag: str | None = None) -> int:
    """Push сотруднику на все его устройства — независимо от того, подключён ли у него Telegram.
    key — защита от повторов (как у клиента, с префиксом staff:); tag — группировка уведомлений на телефоне
    (по умолчанию — по заказу из key)."""
    if not st or not st.is_active:
        return 0
    subs = list((await db.execute(staff_subs_query(st))).scalars().all())
    return await _deliver(db, st.tenant_id, subs, f"staff:{key}", text_html, url, push,
                          tag or thread_tag(f"staff:{key}", st.id))


def url_from(markup: dict | None) -> str | None:
    """Ссылка «Открыть заказ / чат» из кнопок сообщения бота → куда вести по нажатию на push."""
    for row in (markup or {}).get("inline_keyboard") or []:
        for b in row:
            u = (b.get("web_app") or {}).get("url") or b.get("url")
            if u:
                base = settings.public_url.rstrip("/")
                return u[len(base):] or "/" if u.startswith(base) else u
    return None


# ---------------- API ----------------

class SubIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)
    user_agent: str | None = Field(default=None, max_length=300)


# Серверы push браузеров (Chrome/Яндекс/Opera/Samsung — FCM, Firefox, Edge, Safari). На другие адреса сервер
# не ходит: иначе подписка с адресом внутренней сети заставила бы сервер слать туда запросы (SSRF).
PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", ".push.services.mozilla.com", ".notify.windows.com",
              ".push.apple.com", ".yandex.ru", ".yandex.net")  # Яндекс Браузер — на случай своего push-сервера


def push_host_ok(endpoint: str) -> bool:
    try:
        u = urlsplit(endpoint)
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and port in (None, 443) and any(
        host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


@router.get("/key")
async def public_key(db: DB, tenant: CurrentTenant):
    _, pub = vapid(tenant)
    await db.commit()
    return {"key": pub}


@router.post("/subscribe")
async def subscribe(body: SubIn, db: DB, tenant: CurrentTenant, customer: OptCustomer):
    if not customer:
        raise HTTPException(401, "Войдите, чтобы получать уведомления")
    if not push_host_ok(body.endpoint):
        raise HTTPException(422, "Неверная подписка")
    try:
        if len(unb64u(body.p256dh)) != 65 or len(unb64u(body.auth)) != 16:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Неверная подписка") from None
    old = (await db.execute(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))).scalar_one_or_none()
    staff_id = keep_staff(old, tenant.id)
    if old:
        await db.delete(old)
        await db.flush()
    db.add(PushSubscription(tenant_id=tenant.id, customer_id=customer.id, endpoint=body.endpoint, staff_user_id=staff_id,
                            p256dh=body.p256dh, auth=body.auth, user_agent=body.user_agent))
    # не больше MAX_PER_CUSTOMER устройств: старые подписки вытесняются
    ids = (await db.execute(select(PushSubscription.id).where(PushSubscription.customer_id == customer.id)
                            .order_by(PushSubscription.id.desc()).offset(MAX_PER_CUSTOMER - 1))).scalars().all()
    if ids:
        await db.execute(delete(PushSubscription).where(PushSubscription.id.in_(ids)))
    await db.commit()
    return {"ok": True}


class NativeIn(BaseModel):
    token: str = Field(min_length=20, max_length=1000, pattern=r"^[A-Za-z0-9_:\-]+$")
    platform: str = Field(default="android", pattern=r"^(android|ios)$")


@router.post("/native")
async def native(body: NativeIn, db: DB, tenant: CurrentTenant, customer: OptCustomer):
    """Токен устройства из приложения: Android — Firebase, iPhone — Apple (APNs).
    Уведомления приходят на аккаунт, в который вошли в приложении."""
    if not customer:
        raise HTTPException(401, "Войдите, чтобы получать уведомления")
    if body.platform == "ios" and not re.fullmatch(r"[0-9a-fA-F]{64,200}", body.token):
        raise HTTPException(422, "Неверный токен устройства")
    endpoint = (apns.PREFIX + body.token.lower()) if body.platform == "ios" else (fcm.PREFIX + body.token)
    old = (await db.execute(select(PushSubscription).where(PushSubscription.endpoint == endpoint))).scalar_one_or_none()
    if old and old.customer_id == customer.id:
        old.failed = 0
        await db.commit()
        return {"ok": True}
    staff_id = keep_staff(old, tenant.id)
    if old:
        await db.delete(old)
        await db.flush()
    db.add(PushSubscription(tenant_id=tenant.id, customer_id=customer.id, endpoint=endpoint, p256dh="", auth="",
                            staff_user_id=staff_id, user_agent=f"app:{body.platform}"))
    ids = (await db.execute(select(PushSubscription.id).where(PushSubscription.customer_id == customer.id)
                            .order_by(PushSubscription.id.desc()).offset(MAX_PER_CUSTOMER))).scalars().all()
    if ids:
        await db.execute(delete(PushSubscription).where(PushSubscription.id.in_(ids)))
    await db.commit()
    return {"ok": True}


class UnsubIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)


@router.post("/unsubscribe")
async def unsubscribe(body: UnsubIn, db: DB, customer: OptCustomer):
    conds = [PushSubscription.endpoint == body.endpoint]
    if customer:
        conds.append(PushSubscription.customer_id == customer.id)
    # устройство, на которое сотрудник включил уведомления управления, остаётся за ним
    await db.execute(update(PushSubscription).where(*conds, PushSubscription.staff_user_id.is_not(None))
                     .values(customer_id=None))
    await db.execute(delete(PushSubscription).where(*conds, PushSubscription.staff_user_id.is_(None)))
    await db.commit()
    return {"ok": True}


def keep_staff(old: PushSubscription | None, tenant_id: int) -> int | None:
    """Переподписка клиентом не снимает отметку «уведомления управления» с того же устройства."""
    return old.staff_user_id if old and old.tenant_id == tenant_id else None


@router.post("/test")
async def test(db: DB, tenant: CurrentTenant, customer: OptCustomer):
    """Проверка: прислать push на все устройства клиента."""
    if not customer:
        raise HTTPException(401, "Требуется вход")
    n = await send_customer(db, tenant.id, customer.id, f"test:{customer.id}:{int(time.time())}",
                            f"{tenant.title}\nУведомления включены. Сюда придут статусы заказов и ответы менеджера.", "/profile",
                            push=(tenant.title, "Уведомления включены. Сюда придут статусы заказов и ответы менеджера."))
    return {"sent": n}
