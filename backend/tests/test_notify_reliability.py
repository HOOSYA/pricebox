"""Надёжность уведомлений и рассылки: без утечек токенов, без потерь важных событий, без «сожжённых» писем."""
import asyncio
import logging

import aiosmtplib
import httpx
import pytest

from app.notify import push
from app.notify import service as ns
from app.notify import telegram as tg

TOKEN = "123456789:AAH" + "x" * 32


# ---------------- токены ботов не попадают в логи ----------------

def test_redact_filter_hides_bot_token(caplog):
    rec = logging.LogRecord("httpx", logging.WARNING, __file__, 1,
                            "HTTP Request: POST %s", (f"https://api.telegram.org/bot{TOKEN}/sendMessage",), None)
    tg.RedactTokens().filter(rec)
    msg = rec.getMessage()
    assert TOKEN not in msg and "bot<скрыто>/sendMessage" in msg
    assert tg.redact(f"/file/bot{TOKEN}/photos/1.jpg") == "/file/bot<скрыто>/photos/1.jpg"


def test_worker_silences_httpx_and_installs_filter():
    import app.worker  # noqa: F401 — импорт настраивает логирование воркера

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING
    assert any(isinstance(f, tg.RedactTokens) for h in logging.getLogger().handlers for f in h.filters)


def test_retry_after_parsed():
    assert tg._retry_after({"ok": False, "error_code": 429, "parameters": {"retry_after": 35}}) == 35
    assert tg._retry_after({"ok": False}) == 0
    assert tg._retry_after({"parameters": {"retry_after": "x"}}) == 0


# ---------------- скачивание с лимитом ----------------

def _patch_client(monkeypatch, handler):
    real = httpx.AsyncClient

    def make(*a, **kw):
        kw.pop("proxy", None)
        return real(*a, transport=httpx.MockTransport(handler), **kw)
    monkeypatch.setattr(httpx, "AsyncClient", make)


def test_get_limited_stops_on_big_file(monkeypatch):
    _patch_client(monkeypatch, lambda req: httpx.Response(200, content=b"x" * 5000))
    with pytest.raises(ValueError):
        asyncio.run(tg.get_limited("https://example.org/f", limit=1000))
    assert asyncio.run(tg.get_limited("https://example.org/f", limit=10_000)) == b"x" * 5000


def test_get_limited_http_error(monkeypatch):
    _patch_client(monkeypatch, lambda req: httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(tg.get_limited("https://example.org/f", limit=1000))


# ---------------- push: разные заказы не затирают друг друга ----------------

def test_push_thread_tag():
    assert push.thread_tag("t1:order:15:status:7", 3) == "order:15"
    assert push.thread_tag("t1:order:16:new", 3) == "order:16"
    assert push.thread_tag("staff:t1:order:15:new:999", 3) == "order:15"
    assert push.thread_tag("t1:chat:44", 3) == "chat:3"
    assert push.thread_tag("access:3:approved:1", 3) == "access:3"


# ---------------- клиент узнаёт о важном событии хотя бы одним каналом ----------------

class _Entry:
    def __init__(self, status="sending"):
        self.status = status


def _wire(monkeypatch, *, send_status="sent", send_retry=False, push_sent=0, opted=False, claimed=True):
    calls = {"email": 0, "send": 0}

    async def claim(db, tenant_id, key, *a, **kw):
        return _Entry() if claimed else None

    async def send(db, entry, *a, **kw):
        calls["send"] += 1
        entry.status = send_status
        return send_retry

    async def push_send(*a, **kw):
        return push_sent

    async def opted_out(*a, **kw):
        return opted

    async def email(*a, **kw):
        calls["email"] += 1
        return False
    monkeypatch.setattr(ns, "_claim", claim)
    monkeypatch.setattr(ns, "_send", send)
    monkeypatch.setattr(push, "send_customer", push_send)
    monkeypatch.setattr(ns, "opted_out", opted_out)
    monkeypatch.setattr(ns, "_email_fallback", email)
    return calls


TARGET = [{"bot": "client", "id": "1", "prov": "telegram", "key": "client"}]


def _run(targets, last=True):
    async def go():
        ns.LAST_TRY.set(last)
        return await ns.send_client(None, 1, targets, "t1:order:5:status:9", "order_client", 5, "Заказ <b>№5</b> принят",
                                    None, customer_id=7, push_text=("Заказ №5 принят", "Сумма 100 ₽"))
    return asyncio.run(go())


def test_no_channels_falls_back_to_email(monkeypatch):
    calls = _wire(monkeypatch)
    _run([])
    assert calls["email"] == 1


def test_messenger_delivered_no_email(monkeypatch):
    calls = _wire(monkeypatch, send_status="sent")
    _run(TARGET)
    assert calls["email"] == 0


def test_already_sent_on_retry_no_email(monkeypatch):
    calls = _wire(monkeypatch, claimed=False)
    _run(TARGET)
    assert calls["email"] == 0 and calls["send"] == 0


def test_push_delivered_no_email(monkeypatch):
    calls = _wire(monkeypatch, push_sent=1)
    _run([])
    assert calls["email"] == 0


def test_bot_blocked_falls_back_to_email(monkeypatch):
    calls = _wire(monkeypatch, send_status="failed", send_retry=False)
    _run(TARGET)
    assert calls["email"] == 1


def test_temporary_failure_waits_for_last_try(monkeypatch):
    calls = _wire(monkeypatch, send_status="failed", send_retry=True)
    assert _run(TARGET, last=False) is True  # задача повторится — письмо пока не шлём
    assert calls["email"] == 0
    _run(TARGET, last=True)
    assert calls["email"] == 1


def test_opted_out_client_gets_no_email(monkeypatch):
    calls = _wire(monkeypatch, opted=True)
    _run([])
    assert calls["email"] == 0


def test_order_event_letter_is_safe():
    from app.models import Tenant
    from app.notify import email_tpl

    t = Tenant(slug="x", name="Цветы", title="Цветы", settings={})
    subject, plain, page = email_tpl.order_event(t, "Заказ №5\r\nBcc: evil@x.ru", "<img src=x onerror=alert(1)>", "/orders/5")
    assert "\n" not in subject and "\r" not in subject
    assert "<img src=x" not in page and "&lt;img" in page
    assert "/orders/5" in plain


# ---------------- рассылка: временный сбой почты — повтор, а не ошибка ----------------

def test_mail_transient_classification():
    from app.mailing.service import is_transient

    assert is_transient(aiosmtplib.SMTPServerDisconnected("lost"))
    assert is_transient(aiosmtplib.SMTPConnectError("refused"))
    assert is_transient(aiosmtplib.SMTPResponseException(451, "try later"))
    assert is_transient(aiosmtplib.SMTPRecipientsRefused([aiosmtplib.SMTPRecipientRefused(450, "busy", "a@b.ru")]))
    assert not is_transient(aiosmtplib.SMTPRecipientsRefused([aiosmtplib.SMTPRecipientRefused(550, "unknown", "a@b.ru")]))
    assert not is_transient(aiosmtplib.SMTPDataError(554, "spam"))
    assert not is_transient(RuntimeError("Почта не настроена"))


def test_mailing_subject_and_sender_are_one_line():
    from app.mailing.router import SendIn
    from app.mailing.service import sender_name
    from app.models import StaffUser, Tenant

    assert SendIn(subject="Прайс\r\nBcc: evil@x.ru").subject == "Прайс Bcc: evil@x.ru"
    with pytest.raises(ValueError):
        SendIn(subject=" \n \n ")
    n = sender_name(Tenant(slug="x", name="Цвет\nомания", title="x"), StaffUser(name="Таня\r\nBcc: x"))
    assert "\n" not in n and "\r" not in n and n.startswith("Таня")


# ---------------- резервные копии: задание не затирается вторым запросом ----------------

def test_backup_request_is_exclusive(tmp_path, monkeypatch):
    import json
    import os

    from fastapi import HTTPException

    from app import backups

    monkeypatch.setattr(backups, "CTL", str(tmp_path))
    rid = backups._request({"action": "backup", "files": False})
    with pytest.raises(HTTPException) as e:
        backups._request({"action": "restore", "name": "db-x.sql.gz"})
    assert e.value.status_code == 409
    data = json.loads((tmp_path / "request.json").read_text())
    assert data == {"action": "backup", "files": False, "id": rid}  # первое задание не подменено
    assert [f for f in os.listdir(tmp_path) if f.endswith(".tmp")] == []  # временные файлы убраны


# ---------------- без Telegram клиент всё равно получает MAX/push/письмо ----------------

def test_client_notified_when_telegram_off(monkeypatch):
    from types import SimpleNamespace

    got = []

    async def off():
        return False

    async def targets(db, cid, event):
        return []

    async def send_client(db, tenant_id, targets, key, kind, ref_id, text, markup, customer_id=None, push_text=None,
                          event="orders"):
        got.append((key, push_text, event))
        return False
    monkeypatch.setattr(tg, "enabled", off)
    monkeypatch.setattr(ns, "client_targets", targets)
    monkeypatch.setattr(ns, "send_client", send_client)
    o = SimpleNamespace(id=5, number=12, customer_id=7, contact={}, claim_status="resolved", items=[], manager_id=None,
                        org_id=None, point_id=None)
    tenant = SimpleNamespace(id=1, settings={})
    asyncio.run(ns.notify_work(None, (o, tenant, [], None), "claimres:123"))
    assert got and got[0][0] == "t1:order:5:claimres:123" and "рассмотрена" in got[0][1][0]


def test_claim_resolved_goes_to_order_audience(monkeypatch):
    """ИП: «претензия рассмотрена» — не только автору, но и владельцу/«всем адресам», у каждого свой ключ."""
    from types import SimpleNamespace

    got = []

    async def targets(db, cid, event):
        return [{"bot": "client", "id": str(cid), "prov": "telegram", "key": "client"}]

    async def send_client(db, tenant_id, targets, key, kind, ref_id, text, markup, customer_id=None, push_text=None,
                          event="orders"):
        got.append((key, customer_id))
        return False

    async def audience(db, o):
        return [o.customer_id, 99]  # автор + владелец/«все адреса» (client_audience уже без дублей)

    monkeypatch.setattr(ns, "client_targets", targets)
    monkeypatch.setattr(ns, "send_client", send_client)
    monkeypatch.setattr(ns, "client_audience", audience)
    o = SimpleNamespace(id=5, number=12, customer_id=7, contact={}, claim_status="resolved", items=[], manager_id=None,
                        org_id=1, point_id=2)
    tenant = SimpleNamespace(id=1, settings={})
    asyncio.run(ns.notify_work(None, (o, tenant, [], None), "claimres:123"))
    assert sorted(got) == [("t1:order:5:claimres:123", 7), ("t1:order:5:claimres:123:c99", 99)]


def test_login_prompt_shows_device(monkeypatch):
    from app.auth import router as auth_router
    from app.notify import bot

    sent = []

    async def describe(code, provider):
        return {"link": False, "name": "", "device": "Chrome, <Windows>", "pin": 47, "ts": 1767000000}

    async def call(method, **p):
        sent.append(p["text"])
        return {}
    monkeypatch.setattr(auth_router, "bot_describe", describe)
    monkeypatch.setattr(tg, "call", call)
    asyncio.run(bot.client_login_prompt(1, "abc"))
    assert "Chrome, &lt;Windows&gt;" in sent[0] and "Это не я" in sent[0]

    async def describe_old(code, provider):  # вход начат до обновления: без кода сверки подтвердить нельзя
        return {"link": False, "name": ""}
    monkeypatch.setattr(auth_router, "bot_describe", describe_old)
    asyncio.run(bot.client_login_prompt(1, "abc"))
    assert "устарела" in sent[1]
