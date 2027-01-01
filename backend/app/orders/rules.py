"""Что клиент может сам сделать со своим заказом — настройки менеджера поверх настроек компании.

Слои (как у окон приёма заказов): значения по умолчанию ← ``tenant.settings["client_rules"]`` (старший
менеджер, «для всех») ← ``staff.settings["client_rules"]`` менеджера заказа (его клиенты).

Окно действия:
  off        — клиент сам не может, только через чат с менеджером;
  new        — пока заказ «Новый» — сразу;
  until_pick — пока «Новый» — сразу, после принятия и до начала сборки — запросом, менеджер подтверждает.
После начала сборки (wh_state) и в статусах «Собран»/«Завершён»/«Отменён» — только через менеджера.
"""
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, StaffUser, Tenant

Window = Literal["off", "new", "until_pick"]
WINDOWS = ("off", "new", "until_pick")

DEFAULTS: dict = {
    "items_add": "new",      # добавлять позиции и увеличивать количество
    "items_remove": True,    # удалять позиции и уменьшать количество (в том же окне, что добавление)
    "merge_open": True,      # при оформлении корзины предлагать дописать в открытый заказ на ту же дату/адрес
    "cancel": "new",         # отменить заказ
    "delivery": "new",       # сменить дату и адрес/способ доставки
    "org_chat": "split",     # ИП: чат нового заказа — split (ветка адреса) | common (в общем чате)
}
LABELS = {
    "items_add": "Клиент добавляет позиции",
    "items_remove": "Клиент удаляет и уменьшает позиции",
    "merge_open": "Предлагать дописать в открытый заказ",
    "cancel": "Клиент отменяет заказ",
    "delivery": "Клиент меняет дату и адрес",
    "org_chat": "Чат ИП у нового заказа",
}
_WINDOW_KEYS = ("items_add", "cancel", "delivery")
_BOOL_KEYS = ("items_remove", "merge_open")
LOCKED_STATUSES = ("assembled", "done", "cancelled")

Mode = Literal["direct", "request"]


def clean(data: dict | None) -> dict:
    """Только известные ключи с допустимыми значениями (частичный набор — для слоя)."""
    out: dict = {}
    for k, v in (data or {}).items():
        if k in _WINDOW_KEYS and v in WINDOWS:
            out[k] = v
        elif k in _BOOL_KEYS and isinstance(v, bool):
            out[k] = v
        elif k == "org_chat" and v in ("split", "common"):
            out[k] = v
    return out


def merged(tenant: Tenant, manager: StaffUser | None) -> dict:
    r = {**DEFAULTS, **clean((tenant.settings or {}).get("client_rules"))}
    if manager is not None and manager.is_active:
        r.update(clean((manager.settings or {}).get("client_rules")))
    return r


async def for_order(db: AsyncSession, tenant: Tenant, o: Order) -> dict:
    m = await db.get(StaffUser, o.manager_id) if o.manager_id else None
    return merged(tenant, m)


def in_work(o: Order) -> bool:
    """Заказ ещё можно менять без пересборки: не собран, не закрыт, кладовщик не начал."""
    return o.status not in LOCKED_STATUSES and not o.wh_state


def mode(o: Order, rules: dict, action: str) -> Mode | None:
    """Как клиент может сделать действие: сразу, запросом менеджеру или никак (None — только через чат).

    action: items_add | items_remove | cancel | delivery
    """
    if not in_work(o):
        return None
    if action == "items_remove":
        if not rules.get("items_remove"):
            return None
        window = rules.get("items_add", "off")
    else:
        window = rules.get(action, "off")
    if window == "off":
        return None
    if o.status == "new":
        return "direct"
    return "request" if window == "until_pick" else None


def describe(o: Order, rules: dict) -> dict:
    """Для страницы заказа клиента: что и как ему доступно."""
    return {a: mode(o, rules, a) for a in ("items_add", "items_remove", "cancel", "delivery")}
