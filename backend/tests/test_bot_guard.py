"""Вход через бота: сверка кода, «Это не я», вход по кнопке для аккаунтов сотрудников."""
import asyncio
import json

from app.auth import bot_guard
from app.auth import router as auth_router
from tests.test_staff_notify import FakeRedis


def test_pin_choices():
    for _ in range(200):
        pin = bot_guard.new_pin()
        ch = bot_guard.pin_choices(pin)
        assert 10 <= pin <= 99 and pin in ch and len(set(ch)) == 3 and all(10 <= n <= 99 for n in ch)
    assert bot_guard.pin_ok({"pin": 47}, "47") and not bot_guard.pin_ok({"pin": 47}, "48")
    assert not bot_guard.pin_ok({"pin": 47}, None) and not bot_guard.pin_ok({}, "47")


def test_keyboard_fits_telegram():
    kb = bot_guard.pin_keyboard("s:login", "x" * 32, 47, "s:notme")
    datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    assert len(datas) == 4 and all(len(d.encode()) <= 64 for d in datas)
    assert any(d.endswith(":47") for d in datas) and datas[-1] == "s:notme:" + "x" * 32


def test_device_id_format():
    assert bot_guard.device_ok("a" * 22) and not bot_guard.device_ok("short") and not bot_guard.device_ok("a b" * 10)
    assert bot_guard.device_ok(None) is None


def test_known_devices(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(bot_guard, "get_redis", lambda: r)
    dev = "d" * 22
    assert not asyncio.run(bot_guard.is_known("s", 5, dev))
    assert asyncio.run(bot_guard.remember("s", 5, dev)) is True  # новое устройство
    assert asyncio.run(bot_guard.remember("s", 5, dev)) is False
    assert asyncio.run(bot_guard.is_known("s", 5, dev)) and not asyncio.run(bot_guard.is_known("s", 6, dev))
    asyncio.run(bot_guard.forget("s", 5))
    assert not asyncio.run(bot_guard.is_known("s", 5, dev))


def _ticket(r, **extra):
    st = {"t": 1, "p": "telegram", "s": "wait", "link": None, "name": "", "dev": "Chrome, Windows", "dev_id": None,
          "pin": 47, "ts": 1767000000, "tgu": None, **extra}
    r.d["auth:bot:abc"] = json.dumps(st)


def _setup(monkeypatch, handoff=False):
    r = FakeRedis()
    audits = []

    async def audit_bot(tenant_id, action, st, uid):
        audits.append(action)

    async def needs(db, st, uid):
        return handoff
    monkeypatch.setattr(auth_router, "get_redis", lambda: r)
    monkeypatch.setattr(bot_guard, "get_redis", lambda: r)
    monkeypatch.setattr(auth_router, "_audit_bot", audit_bot)
    monkeypatch.setattr(bot_guard, "needs_handoff", needs)
    return r, audits


def test_wrong_pin_burns_ticket(monkeypatch):
    r, audits = _setup(monkeypatch)
    _ticket(r)
    res = asyncio.run(auth_router.bot_confirm("abc", "telegram", "100", {}, True, "48"))
    assert "не совпал" in res["error"] and audits == ["auth.bot_login_bad_pin"]
    st = json.loads(r.d["auth:bot:abc"])
    assert st["s"] == "no" and st["why"] == "pin"
    res = asyncio.run(auth_router.bot_confirm("abc", "telegram", "100", {}, True, "47"))
    assert "использована" in res["error"]  # верный код после неверного уже не поможет


def test_not_me(monkeypatch):
    r, audits = _setup(monkeypatch)
    _ticket(r)
    assert asyncio.run(auth_router.bot_confirm("abc", "telegram", "100", {}, False)) == {"denied": True}
    assert json.loads(r.d["auth:bot:abc"])["why"] == "notme" and audits == ["auth.bot_login_denied"]


def test_right_pin(monkeypatch):
    r, _ = _setup(monkeypatch)
    _ticket(r)
    assert asyncio.run(auth_router.bot_confirm("abc", "telegram", "100", {"name": "A"}, True, "47")) == {}
    st = json.loads(r.d["auth:bot:abc"])
    assert st["s"] == "ok" and st["uid"] == "100"


def test_staff_account_gets_handoff(monkeypatch):
    r, _ = _setup(monkeypatch, handoff=True)
    _ticket(r)
    res = asyncio.run(auth_router.bot_confirm("abc", "telegram", "100", {}, True, "47"))
    assert "/login?bh=" in res["handoff"]
    assert json.loads(r.d["auth:bot:abc"])["s"] == "away"  # устройство, начавшее вход, сессию не получит
    tok = res["handoff"].split("bh=")[1]
    d = asyncio.run(bot_guard.handoff_take(tok))
    assert d["kind"] == "customer" and d["uid"] == "100"
    assert asyncio.run(bot_guard.handoff_take(tok)) is None  # одноразовая


def test_same_telegram_mini_app_is_same_device():
    st = {"tgu": "100", "p": "telegram", "t": 1}
    assert asyncio.run(bot_guard.needs_handoff(None, st, "100")) is False


def test_link_needs_handoff_only_for_merge_or_staff(monkeypatch):
    from types import SimpleNamespace

    class Res:
        def __init__(self, v):
            self.v = v

        def scalar_one_or_none(self):
            return self.v

    def db_with(ident_cid):
        class DB:
            async def execute(self, q):
                return Res(ident_cid)
        return DB()

    async def no_staff(db, t, p, uid):
        return None

    async def staff(db, t, p, uid):
        return SimpleNamespace(id=9, customer_id=None)
    st = {"p": "telegram", "t": 1, "link": 5}
    monkeypatch.setattr(bot_guard, "staff_of", no_staff)
    assert asyncio.run(bot_guard.needs_handoff(db_with(None), st, "100")) is False  # новый способ входа
    assert asyncio.run(bot_guard.needs_handoff(db_with(5), st, "100")) is False  # уже свой
    assert asyncio.run(bot_guard.needs_handoff(db_with(7), st, "100")) is True  # объединение с чужим аккаунтом
    monkeypatch.setattr(bot_guard, "staff_of", staff)
    assert asyncio.run(bot_guard.needs_handoff(db_with(None), st, "100")) is True  # Telegram сотрудника


class _Req:
    def __init__(self, dev=None, ua=""):
        self.headers = {k: v for k, v in (("x-device", dev), ("user-agent", ua)) if v}


def test_same_origin_requires_same_browser_mark():
    """Ссылки из писем и VK: «тот же браузер» — только при совпавшей метке X-Device; без метки — не тот же."""
    a, b = "a" * 22, "b" * 22
    o = bot_guard.origin(_Req(a, "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0"))
    assert o["dev"] == "Chrome, Windows" and o["dh"] and a not in json.dumps(o)  # метка хранится только хэшем
    assert bot_guard.same_origin(o, _Req(a))
    assert not bot_guard.same_origin(o, _Req(b)) and not bot_guard.same_origin(o, _Req())
    assert not bot_guard.same_origin(bot_guard.origin(_Req()), _Req())  # запрос без метки никому не «свой»
    assert not bot_guard.same_origin(None, _Req(a))
    assert auth_router.device_of is bot_guard.device_of
