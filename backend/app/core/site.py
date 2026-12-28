"""Адрес сайта и HTTPS (Настройки → Адрес сайта).

Перед сайтом стоит встроенный Caddy (сервис caddy). По умолчанию он отдаёт сайт по HTTP на порту 80.
HTTPS — два варианта:
  auto — Caddy выпускает сертификат Let's Encrypt на домен и сам его продлевает;
  own  — свой сертификат компании (например, купленный wildcard *.company.ru для поддомена): загружается
         в админке файлами .crt и .key, продлевать — загрузкой нового.
В обоих случаях HTTP перенаправляется на HTTPS. Caddy сохраняет конфигурацию в своём томе (--resume).

Если Caddy нет (HTTPS делает внешний прокси, как у установок за своим nginx) — раздел только показывает адрес.
"""
import asyncio
import json
import logging
import os
import re
import secrets
import socket
import ssl
from datetime import datetime, timezone
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.audit import audit
from app.core.config import SITE_FILE, settings, site_state
from app.core.deps import DB, CurrentTenant, get_redis, require_role
from app.models import StaffUser

log = logging.getLogger("site")
CADDY = "http://caddy:2019"
CADDY_HOST = "caddy:2019"
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
CERT_WAIT = 90  # с — сколько ждать выпуска сертификата, прежде чем вернуть HTTP


def clean_domain(v: str) -> str:
    d = re.sub(r"^https?://", "", (v or "").strip().lower()).split("/")[0].split(":")[0]
    try:
        d = d.encode("idna").decode()  # цены.рф → xn--…
    except UnicodeError:
        raise HTTPException(422, "Некорректный домен")
    if d and not DOMAIN_RE.match(d):
        raise HTTPException(422, "Домен — вида price.mycompany.ru, без http:// и пути")
    return d


# ---------------- Свой сертификат ----------------

def _x509():
    from cryptography import x509
    return x509


def _der(pem: str) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding
    return _x509().load_pem_x509_certificates(pem.encode())[0].public_bytes(Encoding.DER)


def parse_own(cert_pem: str, key_pem: str, domain: str) -> datetime:
    """Проверка своего сертификата до загрузки: формат, ключ от него, домен, срок. Возвращает дату окончания."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.x509.oid import ExtensionOID, NameOID

    x509 = _x509()
    try:
        chain = x509.load_pem_x509_certificates(cert_pem.encode())
    except ValueError:
        raise HTTPException(422, "Сертификат не читается — нужен файл .crt/.pem в формате PEM (текст «BEGIN CERTIFICATE»)")
    try:
        key = serialization.load_pem_private_key(key_pem.encode(), password=None)
    except (ValueError, TypeError):
        raise HTTPException(422, "Ключ не читается — нужен закрытый ключ .key в формате PEM без пароля")
    leaf = chain[0]
    pub = serialization.PublicFormat.SubjectPublicKeyInfo
    if key.public_key().public_bytes(serialization.Encoding.DER, pub) != leaf.public_key().public_bytes(serialization.Encoding.DER, pub):
        raise HTTPException(422, "Ключ не от этого сертификата")
    try:
        names = leaf.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names = [a.value for a in leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)]
    names = [str(n).lower() for n in names]
    if not any(n == domain or (n.startswith("*.") and domain.split(".", 1)[-1] == n[2:] and domain.count(".") == n.count("."))
               for n in names):
        raise HTTPException(422, f"Сертификат выдан на {', '.join(names) or '—'}, а не на {domain}")
    until = leaf.not_valid_after_utc
    if until <= datetime.now(timezone.utc):
        raise HTTPException(422, f"Срок сертификата истёк {until:%d.%m.%Y}")
    return until


def own_until(st: dict) -> datetime | None:
    try:
        return _x509().load_pem_x509_certificates(st["cert"].encode())[0].not_valid_after_utc
    except (KeyError, ValueError):
        return None


def _key(st: dict) -> str:
    from app.core.integrations import decrypt
    return decrypt(st.get("key") or "")


def caddy_config(st: dict) -> dict:
    domain, https, mode = st.get("domain") or "", bool(st.get("https")), st.get("mode") or "auto"
    rp = {"handler": "reverse_proxy", "upstreams": [{"dial": "web:80"}]}
    plain: dict = {"listen": [":80"], "routes": [{"handle": [rp]}]}
    servers = {"plain": plain}
    apps: dict = {"http": {"servers": servers}}
    if https and domain:
        # Caddy сам добавит в plain перенаправление домена на HTTPS (и ответы на проверку Let's Encrypt)
        secure: dict = {"listen": [":443"], "routes": [{"match": [{"host": [domain]}], "handle": [rp]}]}
        if mode == "own":
            secure["automatic_https"] = {"skip_certificates": [domain]}  # не выпускать — использовать загруженный
            apps["tls"] = {"certificates": {"load_pem": [{"certificate": st["cert"], "key": _key(st), "tags": ["own"]}]}}
        servers["secure"] = secure
        # HTTP → HTTPS для домена (по IP сайт остаётся доступен по HTTP; проверку Let's Encrypt Caddy отвечает раньше маршрутов)
        plain["routes"].insert(0, {"match": [{"host": [domain]}], "handle": [{
            "handler": "static_response", "status_code": 308,
            "headers": {"Location": ["https://{http.request.host}{http.request.uri}"]}}]})
    else:
        plain["automatic_https"] = {"disable": True}
    return {"admin": {"listen": "0.0.0.0:2019", "origins": [CADDY_HOST]}, "apps": apps}


async def _caddy(method: str, path: str, body: dict | None = None) -> httpx.Response:
    async with httpx.AsyncClient(timeout=10) as c:
        return await c.request(method, CADDY + path, json=body, headers={"Host": CADDY_HOST})


async def proxy_here() -> bool:
    """Встроенный Caddy есть и отвечает."""
    try:
        return (await _caddy("GET", "/config/")).status_code == 200
    except httpx.HTTPError:
        return False


async def load(st: dict) -> None:
    r = await _caddy("POST", "/load", caddy_config(st))
    if r.status_code != 200:
        log.error("caddy load: %s %s", r.status_code, r.text[:500])
        raise HTTPException(502, "Встроенный веб-сервер не принял настройки")


def save(st: dict) -> None:
    os.makedirs(os.path.dirname(SITE_FILE), exist_ok=True)
    tmp = SITE_FILE + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, SITE_FILE)


def served_cert(domain: str) -> bytes | None:
    """Какой сертификат Caddy отдаёт по домену (изнутри docker-сети, без проверки цепочки)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection(("caddy", 443), timeout=5) as s, ctx.wrap_socket(s, server_hostname=domain) as t:
            return t.getpeercert(binary_form=True)
    except OSError:
        return None


def cert_until(domain: str) -> datetime | None:
    """Срок действующего сертификата домена (проверяется по-настоящему, с цепочкой доверия)."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((domain, 443), timeout=5) as s, ctx.wrap_socket(s, server_hostname=domain) as t:
            na = t.getpeercert()["notAfter"]
    except (OSError, ssl.SSLError, KeyError):
        return None
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(na), timezone.utc)


async def reaches_us(domain: str) -> bool:
    """Домен ведёт на этот сервер: запрос через интернет на http://домен/ возвращает наш одноразовый код."""
    nonce = secrets.token_urlsafe(12)
    await get_redis().set(f"site:probe:{nonce}", "1", ex=120)
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as c:
            r = await c.get(f"http://{domain}/api/site/probe/{nonce}")
        return r.status_code == 200 and r.text.strip('"') == nonce
    except httpx.HTTPError:
        return False
    finally:
        await get_redis().delete(f"site:probe:{nonce}")


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


async def status() -> dict:
    st = site_state()
    domain, https, mode = st.get("domain") or "", bool(st.get("https")), st.get("mode") or "auto"
    until = None
    if https and domain:
        until = own_until(st) if mode == "own" else await asyncio.to_thread(cert_until, domain)
    return {"proxy": await proxy_here(), "domain": domain, "https": https, "mode": mode, "public_url": settings.public_url,
            "cert_until": until.isoformat() if until else None,
            "own_cert": bool(st.get("cert")), "own_until": _iso(own_until(st))}


async def apply(domain: str, https: bool, mode: str = "auto", cert: str = "", key: str = "") -> dict:
    """Сменить домен и/или HTTPS. Если сертификат не заработал — возвращаем как было."""
    from app.core.integrations import encrypt

    if not await proxy_here():
        raise HTTPException(409, "HTTPS на этом сервере настраивается на внешнем прокси, а не здесь")
    domain = clean_domain(domain)
    if https and not domain:
        raise HTTPException(422, "Для HTTPS нужен домен")
    prev = dict(site_state())
    st = {"domain": domain, "https": https, "mode": mode if mode in ("auto", "own") else "auto"}
    if cert.strip() or key.strip():  # новый свой сертификат
        parse_own(cert.strip(), key.strip(), domain)
        st["cert"], st["key"] = cert.strip() + "\n", encrypt(key.strip() + "\n")
    elif prev.get("cert"):  # прежний свой сертификат остаётся в запасе
        st["cert"], st["key"] = prev["cert"], prev["key"]
    if https and st["mode"] == "own":
        if not st.get("cert"):
            raise HTTPException(422, "Загрузите сертификат и ключ")
        parse_own(st["cert"], _key(st), domain)
    if domain and not await reaches_us(domain):
        raise HTTPException(409, f"{domain} не открывает этот сервер. Проверьте, что A-запись домена указывает на IP "
                                 "сервера (после изменения DNS может пройти до часа) и что открыт порт 80")
    await load(st)
    if https:
        ok = False
        for _ in range(CERT_WAIT // 3 if st["mode"] == "auto" else 3):
            if st["mode"] == "own":
                ok = await asyncio.to_thread(served_cert, domain) == _der(st["cert"])
            else:
                ok = bool(await asyncio.to_thread(cert_until, domain))
            if ok:
                break
            await asyncio.sleep(3)
        if not ok:
            await load(prev)
            raise HTTPException(409, "Сертификат не выпустился. Проверьте, что открыт порт 443, и попробуйте ещё раз "
                                     "через несколько минут" if st["mode"] == "auto" else
                                     "Веб-сервер не принял сертификат — проверьте, что загружена полная цепочка")
    save(st)
    return await status()


async def sync_on_start() -> None:
    """После перезапуска: если в Caddy нет нашей конфигурации (например, удалили его том) — загружаем."""
    st = site_state()
    if not st.get("domain"):
        return
    for _ in range(20):
        if await proxy_here():
            try:
                await load(st)
            except HTTPException:
                pass
            return
        await asyncio.sleep(3)


# ---------------- API ----------------

router = APIRouter(tags=["site"])


async def _site_admin(tenant: CurrentTenant, user: Annotated[StaffUser, Depends(require_role("owner"))]) -> StaffUser:
    """Домен и HTTPS — общие для всего сервера (Caddy, один site.json): меняет только владелец основного магазина
    или разработчик. Право «Компания» (название, логотип) сюда не пускает — неверный домен кладёт весь сайт."""
    if tenant.slug != settings.default_tenant and user.role != "developer":
        raise HTTPException(403, "Адрес сайта настраивается в основном магазине")
    return user


Staff = Annotated[StaffUser, Depends(_site_admin)]


@router.get("/api/site/probe/{nonce}", include_in_schema=False)
async def probe(nonce: str):
    if not await get_redis().get(f"site:probe:{nonce[:40]}"):
        raise HTTPException(404)
    return nonce


@router.get("/api/admin/site")
async def get_site(staff: Staff):
    return await status()


class SiteIn(BaseModel):
    domain: str = Field("", max_length=253)
    https: bool = False
    mode: str = Field("auto", pattern="^(auto|own)$")
    cert: str = Field("", max_length=50_000)  # своя цепочка сертификатов (PEM)
    key: str = Field("", max_length=20_000)   # закрытый ключ (PEM), хранится зашифрованным


@router.put("/api/admin/site")
async def put_site(body: SiteIn, db: DB, tenant: CurrentTenant, staff: Staff):
    out = await apply(body.domain, body.https, body.mode, body.cert, body.key)
    await audit(db, tenant.id, staff.id, "site.update", "tenant", tenant.id,
                {"domain": out["domain"], "https": out["https"], "mode": out["mode"], "new_cert": bool(body.cert)})
    await db.commit()
    return out
