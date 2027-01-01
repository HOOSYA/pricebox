"""Правила правки заказа клиентом (rules.mode) и описание запросов — без БД."""
import asyncio
from datetime import date

import pytest
from fastapi import HTTPException

from app.models import Order, OrderItem, StaffUser, Tenant
from app.orders import changes, rules

ACTIONS = ("items_add", "items_remove", "cancel", "delivery")
WORK = ("accepted", "processing", "awaiting")


def order(status="new", wh=None) -> Order:
    return Order(status=status, wh_state=wh, items=[])


def r(**kw) -> dict:
    return {**rules.DEFAULTS, **kw}


@pytest.mark.parametrize("action", ACTIONS)
def test_off_never(action):
    key = "items_add" if action == "items_remove" else action
    for st in ("new",) + WORK:
        assert rules.mode(order(st), r(**{key: "off"}), action) is None


@pytest.mark.parametrize("action", ACTIONS)
def test_window_new(action):
    key = "items_add" if action == "items_remove" else action
    rr = r(**{key: "new"})
    assert rules.mode(order("new"), rr, action) == "direct"
    for st in WORK:
        assert rules.mode(order(st), rr, action) is None


@pytest.mark.parametrize("action", ACTIONS)
def test_window_until_pick(action):
    key = "items_add" if action == "items_remove" else action
    rr = r(**{key: "until_pick"})
    assert rules.mode(order("new"), rr, action) == "direct"
    for st in WORK:
        assert rules.mode(order(st), rr, action) == "request"


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("wh", ["picking", "picked"])
def test_after_pick_started_only_manager(action, wh):
    rr = {k: "until_pick" for k in ("items_add", "cancel", "delivery")} | {"items_remove": True}
    for st in ("new",) + WORK:
        assert rules.mode(order(st, wh), rr, action) is None


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("st", rules.LOCKED_STATUSES)
def test_locked_statuses(action, st):
    rr = {k: "until_pick" for k in ("items_add", "cancel", "delivery")} | {"items_remove": True}
    assert rules.mode(order(st), rr, action) is None


def test_items_remove_flag():
    rr = r(items_add="until_pick", items_remove=False)
    assert rules.mode(order("new"), rr, "items_remove") is None
    assert rules.mode(order("new"), rr, "items_add") == "direct"
    assert rules.mode(order("accepted"), rr, "items_add") == "request"


def test_describe_and_defaults():
    assert rules.describe(order("new"), rules.DEFAULTS) == {a: "direct" for a in ACTIONS}
    assert rules.describe(order("accepted"), rules.DEFAULTS) == {a: None for a in ACTIONS}


def test_manager_layer_over_tenant():
    t = Tenant(settings={"client_rules": {"cancel": "off", "delivery": "until_pick", "bogus": 1}})
    m = StaffUser(is_active=True, settings={"client_rules": {"cancel": "until_pick", "items_add": "weird"}})
    rr = rules.merged(t, m)
    assert rr["cancel"] == "until_pick" and rr["delivery"] == "until_pick" and rr["items_add"] == "new"
    assert "bogus" not in rr
    m.is_active = False
    assert rules.merged(t, m)["cancel"] == "off"


def test_mode_for_messages():
    o = order("accepted")
    with pytest.raises(HTTPException) as e:
        changes._mode_for(o, r(items_add="until_pick", items_remove=False), {"items_remove"})
    assert e.value.status_code == 403
    assert changes._mode_for(o, r(items_add="until_pick"), {"items_add", "items_remove"}) == "request"
    assert changes._mode_for(order("new"), r(items_add="until_pick"), {"items_add", "items_remove"}) == "direct"
    with pytest.raises(HTTPException) as e:
        changes._mode_for(order("accepted", "picking"), r(items_add="until_pick"), {"items_add"})
    assert e.value.status_code == 409


def test_block_reason():
    assert changes.block_reason(order("accepted")) is None
    assert "Кладовщик" in changes.block_reason(order("accepted", "picking"))
    assert "Собран" in changes.block_reason(order("assembled"))


def test_request_lines():
    p = {"items": {"add": [{"product_id": 1, "title": "Роза Athena 60 см", "qty": 2, "unit_price": 10}],
                   "changes": [{"id": 5, "title": "Тюльпан", "from": 3, "to": 0},
                               {"id": 6, "title": "Гвоздика", "from": 1, "to": 4}]},
         "delivery": {"date": {"from": None, "to": "2027-01-05"}}}
    assert changes.request_lines(p) == ["добавить: Роза Athena 60 см × 2", "убрать: Тюльпан", "Гвоздика: 1 → 4",
                                        "дата: без даты → 5 января"]
    assert changes.request_lines({"cancel": True}) == ["отменить заказ"]
    assert changes.request_kind(p) == "items" and changes.request_kind({"delivery": {"date": {}}}) == "delivery"


def test_apply_delivery_date():
    o = order("new")
    o.desired_date = None
    today = date.today()
    done = changes.apply_delivery(o, {"date": {"from": None, "to": today.isoformat()}})
    assert o.desired_date == today and done[0].startswith("изменил дату на")
    with pytest.raises(HTTPException):
        changes.apply_delivery(o, {"date": {"from": None, "to": "2020-01-01"}})


def test_plan_items_rules():
    asyncio.run(_plan_items_rules())


async def _plan_items_rules():
    it1 = OrderItem(id=1, title="Роза", qty=2, status="ok", unit_price=10, product_id=10)
    it2 = OrderItem(id=2, title="Тюльпан", qty=1, status="replace", unit_price=10, product_id=11)
    o = Order(status="new", items=[it1, it2], kind="order")
    p, needs = await changes.plan_items(None, None, o, changes.ItemsChangeIn(changes=[{"id": 1, "qty": 5}]))
    assert needs == {"items_add"} and p["changes"][0]["to"] == 5
    with pytest.raises(HTTPException) as e:  # позиция другого заказа
        await changes.plan_items(None, None, o, changes.ItemsChangeIn(changes=[{"id": 99, "qty": 1}]))
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:  # сначала решение по замене
        await changes.plan_items(None, None, o, changes.ItemsChangeIn(changes=[{"id": 2, "qty": 3}]))
    assert e.value.status_code == 409
    o2 = Order(status="new", items=[it1], kind="order")
    with pytest.raises(HTTPException) as e:  # пустой заказ — только отмена
        await changes.plan_items(None, None, o2, changes.ItemsChangeIn(changes=[{"id": 1, "qty": 0}]))
    assert e.value.status_code == 422
    with pytest.raises(Exception):  # больше MAX_QTY и цена не принимаются схемой
        changes.ItemsChangeIn(changes=[{"id": 1, "qty": 100000}])
    assert "unit_price" not in changes.AddIn.model_fields
