"""Предзаказ: заказ по полному каталогу (все карточки, не только текущий прайс) в заданные дни недели.

Настройки — tenants.settings["preorder"]:
  mode     auto | open | closed — по расписанию, открыт вручную, закрыт вручную
  periods  [{from_day, from, to_day, to}] — круги недели: «с пн 10:00 до вт 18:00» (день 0 = понедельник)
  opened_at — когда предзаказ открыли вручную (начало круга в режиме open)
  message  — что показать клиенту, пока предзаказ закрыт (необязательно)
  show_prices — показывать ли цену из последнего прайса (по умолчанию да)

Каждый заказ помнит свой круг (orders.preorder_round = начало круга): по нему строится сводка для закупки.
Пока предзаказ закрыт, клиент его не видит вовсе.
"""
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.models import PriceItem, PriceVersion, Product, Tenant
from app.modules import enabled
from app.orders.team import TZ, WEEKDAYS, _hm

DEFAULT = {"mode": "auto", "periods": [], "opened_at": None, "message": "", "show_prices": True}
MAX_PERIODS = 7


def settings_of(tenant: Tenant) -> dict:
    s = {**DEFAULT, **((tenant.settings or {}).get("preorder") or {})}
    s["periods"] = [clean_period(p) for p in s.get("periods") or [] if isinstance(p, dict)][:MAX_PERIODS]
    return s


def clean_period(p: dict) -> dict:
    def day(v, d):
        try:
            return min(6, max(0, int(v)))
        except (TypeError, ValueError):
            return d

    def hm(v, d):
        t = _hm(str(v or d))
        return f"{t.hour:02d}:{t.minute:02d}"

    return {"from_day": day(p.get("from_day"), 0), "from": hm(p.get("from"), "10:00"),
            "to_day": day(p.get("to_day"), 1), "to": hm(p.get("to"), "18:00")}


def _bounds(p: dict, now: datetime) -> tuple[datetime, datetime]:
    """Ближайший к now круг периода: начало не позже now (или следующее, если текущий уже кончился)."""
    week = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    f, t = _hm(p["from"]), _hm(p["to"])
    start = week + timedelta(days=p["from_day"], hours=f.hour, minutes=f.minute)
    end = week + timedelta(days=p["to_day"], hours=t.hour, minutes=t.minute)
    if end <= start:
        end += timedelta(days=7)
    if start > now:
        start, end = start - timedelta(days=7), end - timedelta(days=7)
    return start, end


def describe_period(p: dict) -> str:
    return f"{WEEKDAYS[p['from_day']]} {p['from']} — {WEEKDAYS[p['to_day']]} {p['to']}"


def state(tenant: Tenant, now: datetime | None = None) -> dict:
    """{enabled, open, round, closes_at, next_open, schedule, message}. round — ключ круга (начало, ISO)."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    s = settings_of(tenant)
    out = {"enabled": enabled(tenant, "preorder"), "open": False, "round": None, "closes_at": None,
           "next_open": None, "schedule": "; ".join(describe_period(p) for p in s["periods"]),
           "message": (s["message"] or "").strip(), "mode": s["mode"], "show_prices": bool(s["show_prices"])}
    if not out["enabled"]:
        return out
    if s["mode"] == "open":
        opened = s["opened_at"] or now.isoformat()
        return {**out, "open": True, "round": opened[:19]}
    if s["mode"] == "closed":
        return out
    nxt = None
    for p in s["periods"]:
        start, end = _bounds(p, now)
        if start <= now < end:
            return {**out, "open": True, "round": start.isoformat()[:19], "closes_at": end.isoformat()}
        cand = start + timedelta(days=7) if start <= now else start
        nxt = cand if nxt is None or cand < nxt else nxt
    out["next_open"] = nxt.isoformat() if nxt else None
    return out


def last_prices(tenant_id: int):
    """Последняя известная цена каждой карточки — из самого свежего опубликованного прайса, где она была.
    Возвращает алиас PriceItem поверх подзапроса: те же колонки, что у строки прайса."""
    sq = (select(PriceItem).join(PriceVersion, PriceVersion.id == PriceItem.version_id)
          .where(PriceVersion.tenant_id == tenant_id, PriceVersion.status.in_(("published", "archived")))
          .distinct(PriceItem.product_id).order_by(PriceItem.product_id, PriceItem.version_id.desc())).subquery("lp")
    return aliased(PriceItem, sq)


def pool(tenant: Tenant):
    """(алиас цены, условие соединения, условия отбора) для каталога предзаказа."""
    lp = last_prices(tenant.id)
    return lp, lp.product_id == Product.id, [Product.tenant_id == tenant.id, Product.hidden.is_(False),
                                             Product.no_preorder.is_(False)]


async def count(db, tenant: Tenant) -> int:
    return (await db.execute(select(func.count()).select_from(Product).where(
        Product.tenant_id == tenant.id, Product.hidden.is_(False), Product.no_preorder.is_(False)))).scalar()

