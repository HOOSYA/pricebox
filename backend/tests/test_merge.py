"""«Дописать в открытый заказ»: совпадение заказа с корзиной, правила, сложение количеств — без БД."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.models import Order, OrderItem, PriceItem, Product
from app.orders import merge_api as m, rules, service
from app.orders.delivery import DeliveryIn

D = date(2027, 1, 10)


def _o(**kw) -> Order:
    base = dict(tenant_id=1, customer_id=1, status="new", kind="order", desired_date=D, discount_pct=Decimal(0),
                total=Decimal(0), delivery={"type": "internal", "point_id": 5, "address": "ул. Мира 1"})
    base.update(kw)
    o = Order(**base)
    o.items = []
    return o


def _t(**kw) -> m.Target:
    base = dict(kind="order", desired_date=D, delivery=DeliveryIn(type="internal", point_id=5))
    base.update(kw)
    return m.Target(**base)


def test_match_same_date_address_kind():
    assert m.matches(_o(), _t(), None, None)
    assert not m.matches(_o(), _t(desired_date=date(2027, 1, 11)), None, None)
    assert not m.matches(_o(), _t(desired_date=None), None, None)
    assert not m.matches(_o(), _t(kind="preorder"), None, None)
    assert not m.matches(_o(), _t(delivery=DeliveryIn(type="external", point_id=5)), None, None)
    assert not m.matches(_o(), _t(delivery=DeliveryIn(type="internal", point_id=6)), None, None)


def test_match_address_text_and_pickup():
    assert m.matches(_o(), _t(delivery=DeliveryIn(type="internal", address="  УЛ. мира   1 ")), None, None)
    assert not m.matches(_o(), _t(delivery=DeliveryIn(type="internal", address="ул. Мира 2")), None, None)
    assert m.matches(_o(delivery={"type": "pickup"}), _t(delivery=DeliveryIn(type="pickup")), None, None)


def test_match_org_point():
    ctx = SimpleNamespace(org=SimpleNamespace(id=9))
    o = _o(org_id=9, point_id=5, delivery={"type": "pickup", "point_id": 5})
    assert m.matches(o, _t(delivery=DeliveryIn(type="pickup", point_id=5)), ctx, None)
    assert not m.matches(o, _t(delivery=DeliveryIn(type="pickup", point_id=7)), ctx, None)


def test_match_preorder_round():
    o = _o(kind="preorder", desired_date=None, preorder_round="2027-01-04T00:00:00")
    t = _t(kind="preorder", desired_date=None)
    assert m.matches(o, t, None, "2027-01-04T00:00:00")
    assert not m.matches(o, t, None, "2027-01-11T00:00:00")


def test_allowed_only_direct_and_merge_open():
    r = dict(rules.DEFAULTS)
    assert m.allowed(_o(), r)
    assert not m.allowed(_o(), {**r, "merge_open": False})
    assert not m.allowed(_o(status="accepted"), {**r, "items_add": "until_pick"})  # запрос — не «сразу»
    assert not m.allowed(_o(), {**r, "items_add": "off"})
    assert not m.allowed(_o(wh_state="picking"), r)


def _line(pid: int, price: str, qty: int) -> service.Line:
    p = Product(id=pid, title=f"Роза {pid}")
    p.images = []
    return service.Line(p, PriceItem(product_id=pid, pack_qty=10, price_unit="stem"), qty, Decimal(price))


def test_add_lines_sums_same_product_and_caps():
    o = _o()
    o.items = [OrderItem(id=1, product_id=1, title="Роза 1", unit_price=Decimal(100), qty=2, line_total=Decimal(200),
                         status="ok", price_unit="stem", pack_qty=10),
               OrderItem(id=2, product_id=2, title="Роза 2", unit_price=Decimal(50), qty=998, line_total=Decimal(0),
                         status="ok", price_unit="stem", pack_qty=10)]
    added, new = m.add_lines(o, [_line(1, "100", 3), _line(2, "50", 5), _line(3, "10", 1), _line(1, "120", 1)], [])
    by = {(it.product_id, it.unit_price): it for it in o.items}
    assert by[(1, Decimal(100))].qty == 5
    assert by[(2, Decimal(50))].qty == service.MAX_QTY
    assert by[(1, Decimal(120))].qty == 1  # другая цена — отдельной строкой
    assert len(new) == 2 and len(added) == 4
    service.recalc(o)
    assert o.total == Decimal(100 * 5 + 50 * 999 + 10 + 120)


def test_add_custom_lines_sum_by_title():
    o = _o(kind="preorder")
    o.items = [OrderItem(id=1, product_id=None, title="Пион Сара", unit_price=Decimal(0), qty=2, line_total=Decimal(0),
                         status="ok", price_unit="pack")]
    _, new = m.add_lines(o, [], [("пион  сара", 3, "pack"), ("Гортензия", 1, "piece")])
    assert o.items[0].qty == 5 and len(new) == 1


def test_org_chat_default_rule():
    t = SimpleNamespace(settings={"client_rules": {"org_chat": "common"}})
    assert rules.merged(t, None)["org_chat"] == "common"
    mgr = SimpleNamespace(is_active=True, settings={"client_rules": {"org_chat": "split"}})
    assert rules.merged(t, mgr)["org_chat"] == "split"
