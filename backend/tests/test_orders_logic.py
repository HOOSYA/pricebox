"""Логика заказа без БД: окна приёма, дата получения, позиции и склад."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from fastapi import HTTPException

from app.models import Order, OrderItem
from app.orders import items, service, team, warehouse

TZ = team.TZ


def at(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=TZ)


# 28.12.2026 — понедельник
MON = (2026, 12, 28)


def win(**kw):
    return team.window({"schedule": True, **kw})


def test_window_until_includes_last_minute():
    w = win(days=[0], **{"from": "09:00", "until": "23:59"})
    assert team._open_by_schedule(w, at(*MON, 23, 59, 40))
    assert not team._open_by_schedule(w, at(*MON, 8, 59, 59))


def test_overnight_window():
    """«с 20:00 до 06:00» по понедельникам: открыто вечером пн и ночью на вт, днём закрыто."""
    w = win(days=[0], **{"from": "20:00", "until": "06:00"})
    assert team._open_by_schedule(w, at(*MON, 21, 0))
    assert team._open_by_schedule(w, at(2026, 12, 29, 5, 30))  # вторник утро — хвост окна понедельника
    assert not team._open_by_schedule(w, at(2026, 12, 29, 7, 0))
    assert not team._open_by_schedule(w, at(*MON, 12, 0))
    assert not team._open_by_schedule(w, at(*MON, 3, 0))  # ночь на пн — хвост воскресенья, его нет в днях
    st = team.ordering_state(mock.Mock(settings={"ordering": w}), None, at(*MON, 12, 0))
    assert not st["open"] and st["next_open"].startswith("2026-12-28T20:00")


def test_desired_date_uses_shop_timezone():
    # 28.12 01:00 по Москве = 27.12 22:00 UTC: «вчера» по Москве (27-е) уже в прошлом
    fake = at(*MON, 1, 0)
    with mock.patch.object(service, "datetime", mock.Mock(now=lambda tz=None: fake.astimezone(tz))):
        with pytest.raises(HTTPException):
            service.validate_desired_date(date(2026, 12, 27))
        service.validate_desired_date(date(2026, 12, 28))
        with pytest.raises(HTTPException):
            service.validate_desired_date(date(2026, 12, 28) + timedelta(days=91))


def _order(*rows) -> Order:
    o = Order(tenant_id=1, customer_id=1, status="accepted", discount_pct=Decimal(0), total=Decimal(0))
    o.items = [OrderItem(id=i + 1, product_id=i + 1, title=f"T{i}", unit_price=Decimal(price), qty=qty,
                         line_total=Decimal(0), status=st, price_unit="stem", pack_qty=10)
               for i, (price, qty, st) in enumerate(rows)]
    service.recalc(o)
    return o


def test_mark_removed_item_refused():
    """Убранная позиция (клиент отказался от замены) не должна молча вернуться в сумму отметкой закупки."""
    o = _order(("100", 2, "ok"), ("50", 1, "removed"))
    assert o.total == Decimal("200.00")
    db = mock.Mock()
    with pytest.raises(HTTPException) as e:
        items.mark(db, o, o.items[1], "missing", None, mock.Mock(id=1))
    assert e.value.status_code == 409
    assert o.total == Decimal("200.00")


def test_replacement_accept_resets_picking():
    o = _order(("100", 2, "ok"), ("50", 1, "ok"))
    o.wh_state = "picked"
    for it in o.items:
        it.picked = it.qty
    it = o.items[0]
    it.status = "replace"
    it.replacement = {"state": "proposed", "product_id": 99, "title": "Замена", "pack_qty": 10, "price_unit": "stem",
                      "unit_price": 120.0, "qty": 2, "line_total": 240.0}
    items.decide(mock.Mock(), o, it, True)
    assert it.picked is None and it.wh_mark is None  # «взял» относилось к прежнему товару
    assert o.wh_state == "picking" and o.wh_done_at is None  # заказ снова в сборке
    assert o.total == Decimal("290.00")
    # откат замены — снова прежний товар и снова не взят
    it.picked = 2
    items.restore(mock.Mock(), o, it, mock.Mock(id=1), silent=True)
    assert it.product_id == 1 and it.picked is None and o.total == Decimal("250.00")


def test_resync_keeps_complete_pick():
    o = _order(("100", 2, "ok"))
    o.wh_state = "picked"
    o.items[0].picked = 2
    warehouse.resync(o)
    assert o.wh_state == "picked"
    o.items[0].qty = 3  # менеджер добавил упаковку
    warehouse.resync(o)
    assert o.wh_state == "picking"


def test_published_shortage_counts_as_handled():
    """Менеджер сообщил клиенту «не приехал» — позиция не мешает сборке считаться законченной."""
    o = _order(("100", 2, "ok"), ("50", 3, "missing"))
    o.wh_state = "picked"
    o.items[0].picked, o.items[1].picked = 2, 1
    warehouse.resync(o)
    assert o.wh_state == "picked"


def test_short_reduce_updates_qty_and_total():
    """«Уменьшить до N»: количество позиции становится N, сумма пересчитывается тем же recalc."""
    o = _order(("100", 3, "ok"), ("50", 2, "ok"))
    assert o.total == Decimal("400.00")
    it = o.items[0]
    it.wh_mark, it.wh_qty, it.wh_note = "short", 1, "осталось мало"
    it.qty = it.wh_qty or 0  # как в confirm_wh_mark при reduce=True
    items.mark(mock.Mock(), o, it, "missing", "в наличии 1 из 3 уп. — осталось мало", mock.Mock(id=1))
    assert it.qty == 1 and it.status == "missing"
    assert o.total == Decimal("200.00")  # 1×100 + 2×50


def test_short_reduce_to_zero_drops_from_total():
    """«взял меньше» с N=0 — как «не приехал»: позиция выпадает из суммы заказа."""
    o = _order(("100", 3, "ok"), ("50", 2, "ok"))
    it = o.items[0]
    it.wh_mark, it.wh_qty = "short", 0
    it.qty = it.wh_qty or 0
    items.mark(mock.Mock(), o, it, "missing", "в наличии 0 из 3 уп.", mock.Mock(id=1))
    assert it.qty == 0
    assert o.total == Decimal("100.00")  # только второй товар: 2×50


def test_busy_reason_picking_and_pending():
    """Нельзя молча закрыть заказ: сборка на складе или ожидание ответа клиента по замене."""
    from app.orders import admin

    o = _order(("100", 2, "ok"))
    assert admin._busy_reason(o) is None
    o.wh_state = "picking"
    assert "кладовщик" in admin._busy_reason(o)
    o.wh_state = None
    it = o.items[0]
    it.status = "replace"
    it.replacement = {"state": "proposed", "product_id": 9, "title": "Замена", "pack_qty": 10,
                      "price_unit": "stem", "unit_price": 120.0, "qty": 1, "line_total": 120.0}
    assert "замены" in admin._busy_reason(o)
