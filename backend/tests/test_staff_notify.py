"""Сотрудник без Telegram узнаёт о заказах и сообщениях: push на устройства, резервное письмо (не чаще 1 на заказ
за 10 минут). Получатели — по тем же правилам, что в Telegram."""
import asyncio
from types import SimpleNamespace

from app.notify import push, staff_notify
from app.notify import service as ns
from app.orders import team


class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, nx=False, xx=False, ex=None, keepttl=False):
        if nx and k in self.d or xx and k not in self.d:
            return None
        self.d[k] = v
        return True

    async def exists(self, k):
        return int(k in self.d)

    async def delete(self, *ks):
        n = 0
        for k in ks:
            n += self.d.pop(k, None) is not None
        return n

    async def getdel(self, k):
        return self.d.pop(k, None)

    async def sismember(self, k, v):
        return v in self.d.get(k, set())

    async def sadd(self, k, v):
        s = self.d.setdefault(k, set())
        if v in s:
            return 0
        s.add(v)
        return 1

    async def expire(self, k, t):
        return True


def staff(id, role="manager", tg=None, email=None, notify=None, active=True):
    return SimpleNamespace(id=id, role=role, telegram_id=tg, email=email or f"s{id}@shop.ru", is_active=active,
                           settings={"notify": notify or {}}, tenant_id=1, customer_id=None)


TENANT = SimpleNamespace(id=1, settings={}, title="Магазин", name="Магазин", slug="m")


def test_order_staff_ignores_telegram():
    mgr, senior, owner = staff(1), staff(2, "admin", tg=222), staff(3, "owner")
    people = [mgr, senior, owner]
    assert team.order_staff(TENANT, people, 1, "order_new") == [mgr]  # менеджер без Telegram — получает
    assert team.order_recipients(TENANT, people, 1, "order_new") == ["222"]  # а в Telegram — старшим, как раньше
    assert {s.id for s in team.order_staff(TENANT, people, None, "order_new")} == {2, 3}
    off = staff(1, notify={"order_new": False})
    assert team.order_staff(TENANT, [off, senior], 1, "order_new") == []  # выключил событие — не беспокоим
    buyer = staff(4, "purchasing")
    assert {s.id for s in team.order_staff(TENANT, [mgr, buyer, senior], 1, "items")} == {1, 4}
    assert team.order_staff(TENANT, [staff(1, active=False), senior], 1, "order_new") == [senior]


def test_staff_email_skips_service_address():
    assert staff_notify.staff_email(staff(1, email="customer5@staff.local")) is None
    assert staff_notify.staff_email(staff(1, email="anna@shop.ru")) == "anna@shop.ru"


def run_fanout(monkeypatch, people, tg_chats, tg_state=(False, False), pushed=0, last_try=True, email=True):
    calls = {"push": [], "mail": []}

    async def send_staff_user(db, s, key, *a, **k):
        calls["push"].append((s.id, key))
        return pushed

    async def mail(db, tenant, s, key, *a):
        calls["mail"].append((s.id, key))
        return False

    async def state(db, key):
        return tg_state
    monkeypatch.setattr(push, "send_staff_user", send_staff_user)
    monkeypatch.setattr(staff_notify, "_mail", mail)
    monkeypatch.setattr(staff_notify, "_tg_state", state)
    tok = ns.LAST_TRY.set(last_try)
    try:
        asyncio.run(staff_notify.fanout(None, TENANT, people, tg_chats, "t1:order:5:new", "order_new", 5, "Новый заказ",
                                        {"inline_keyboard": [[{"text": "Открыть", "url": "http://x/admin/orders/5"}]]},
                                        ("Новый заказ №5", "Анна"), email=email, throttle="order:5"))
    finally:
        ns.LAST_TRY.reset(tok)
    return calls


def test_fanout_push_then_email(monkeypatch):
    c = run_fanout(monkeypatch, [staff(1)], [], pushed=1)
    assert c["push"] == [(1, "t1:order:5:new:s1")] and not c["mail"]  # push дошёл — письма нет
    c = run_fanout(monkeypatch, [staff(1)], [], pushed=0)
    assert c["mail"] == [(1, "t1:order:5:new:s1:email")]  # ни Telegram, ни устройств — письмо
    c = run_fanout(monkeypatch, [staff(1)], [], pushed=0, email=False)
    assert not c["mail"]  # смена статуса — только push


def test_fanout_telegram_staff(monkeypatch):
    s = staff(2, tg=222)
    c = run_fanout(monkeypatch, [s], ["222"], tg_state=(True, False))
    assert not c["push"] and not c["mail"]  # Telegram (и push вместе с ним) уже ушёл
    c = run_fanout(monkeypatch, [s], ["222"], tg_state=(False, True), last_try=False)
    assert not c["mail"]  # Telegram ещё повторится — с письмом ждём
    c = run_fanout(monkeypatch, [s], ["222"], tg_state=(False, False))
    assert c["mail"] == [(2, "t1:order:5:new:s2:email")]  # бот заблокирован — письмо


def test_mail_throttled_per_order(monkeypatch):
    from app.core import integrations
    from app.core import queue

    r = FakeRedis()
    sent = []

    async def claim(db, tenant_id, key, recipient, kind, ref_id, channel="telegram"):
        return SimpleNamespace(status="sending", error=None, sent_at=None)

    async def enqueue(name, *a, **k):
        sent.append(a[0])

    async def cfg():
        return SimpleNamespace(email=True)

    class DB:
        async def commit(self):
            pass
    monkeypatch.setattr(staff_notify, "get_redis", lambda: r)
    monkeypatch.setattr(ns, "_claim", claim)
    monkeypatch.setattr(queue, "enqueue", enqueue)
    monkeypatch.setattr(integrations, "get", cfg)
    s = staff(1, email="anna@shop.ru")
    for key in ("t1:order:5:new:s1:email", "t1:order:5:chat:9:s1:email"):
        asyncio.run(staff_notify._mail(DB(), TENANT, s, key, "order_new", 5, "Новый заказ", "/admin/orders/5",
                                       ("Новый заказ №5", "Анна"), "order:5"))
    assert sent == ["anna@shop.ru"]  # второе событие по тому же заказу в течение 10 минут — без письма
    asyncio.run(staff_notify._mail(DB(), TENANT, s, "t1:order:6:new:s1:email", "order_new", 6, "Новый заказ",
                                   "/admin/orders/6", None, "order:6"))
    assert sent == ["anna@shop.ru"] * 2  # другой заказ — своё письмо


def test_staff_email_text():
    from app.notify import email_tpl

    t = SimpleNamespace(id=1, settings={}, title="Магазин", name="m", slug="m")
    subject, plain, _ = email_tpl.order_event(t, "Новый заказ №5", "Анна", "/admin/orders/5", ignore=email_tpl.STAFF_IGNORE)
    assert "Новый заказ №5" in subject and "Управление" in plain


def test_thread_tag_for_staff_orders():
    assert push.thread_tag("staff:t1:order:5:new:s3", 3) == "order:5"
