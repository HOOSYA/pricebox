"""Команда магазина: роли, кто какие заказы видит, кому идут уведомления, когда открыт приём заказов.

Роли (значение в БД → название):
  developer  — Разработчик: всё, плюс интеграции (боты, почта), доступ и права ролей
  owner      — Владелец: всё, кроме настроек разработчика
  admin      — Старший менеджер: все клиенты и заказы, назначение менеджеров, приём заказов для всех
  manager    — Менеджер: только свои клиенты и их заказы, приём заказов для своих клиентов
  purchasing — Закупка: прайс, каталог, наличие позиций в заказах (без контактов клиентов и рассылок)
  storekeeper — Кладовщик: стена заказов и сборка (без цен, сумм и контактов клиентов)
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_

from app.models import Customer, Order, StaffUser, Tenant

TZ = ZoneInfo("Europe/Moscow")
ROLES = {"developer": "Разработчик", "owner": "Владелец", "admin": "Старший менеджер", "manager": "Менеджер",
         "purchasing": "Закупка", "storekeeper": "Кладовщик"}
# Разработчик — полный доступ ко всему (как владелец) + подключения: боты, почта
SENIOR = ("developer", "owner", "admin")
SALES = ("developer", "owner", "admin", "manager")
CATALOG = ("developer", "owner", "admin", "manager", "purchasing")
ITEMS = ("developer", "owner", "admin", "manager", "purchasing")  # отметки наличия по позициям
RANK = {"developer": -1, "owner": 0, "admin": 1, "manager": 2, "purchasing": 3, "storekeeper": 4}


def SENIOR_FOR(tenant: Tenant | None) -> set[str]:  # noqa: N802
    """Роли, которым идут заказы клиентов без менеджера: у кого есть «Заказы» и «Заказы всех менеджеров»."""
    return {r for r in ("developer", *EDITABLE_ROLES) if {"orders", "all_clients"} <= role_perms(tenant, r)}


def can_touch(actor_role: str, role: str | None) -> bool:
    """Может ли сотрудник с ролью actor_role назначить роль role (или менять сотрудника с этой ролью).
    Разработчика — только разработчик; владельца — владелец или разработчик."""
    if role == "developer":
        return actor_role == "developer"
    if role == "owner":
        return actor_role in ("owner", "developer")
    return True

NOTIFY_EVENTS = {
    "order_new": "Новые заказы",
    "order_status": "Смена статуса заказа",
    "order_chat": "Сообщения клиентов в чате на сайте, оценки и претензии",
    "client_message": "Сообщения клиентов в ботах Telegram и MAX",
    "items": "Отметки закупки по позициям (нет, брак, пересорт)",
    "price": "Рассылка о новом прайсе (как клиенту)",
    "registration": "Новые регистрации на одобрение",
}
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


# ---------------- Права ролей (настраивает разработчик) ----------------
# Ключ → (название, пояснение). Разработчик всегда имеет все права + подключения, пользователи, настройка прав.
PERMS = {
    "orders": ("Заказы и клиенты", "Раздел «Заказы» и «Клиенты», чат с клиентом, смена статусов"),
    "all_clients": ("Заказы всех менеджеров", "Видит всех клиентов и заказы, назначает менеджеров; без этого права — только свои клиенты"),
    "items": ("Отметки по позициям", "«Не приехал», «брак», «пересорт» в составе заказа"),
    "supply": ("Раздел «Закупка»", "Сводка позиций по активным заказам, без контактов клиентов"),
    "preorder": ("Предзаказ", "Расписание предзаказа и сводка по нему для закупки"),
    "catalog": ("Прайс и каталог", "Загрузка и публикация прайса, карточки товаров, категории"),
    "mailing": ("Рассылка прайса", "Свой список адресов клиентов и рассылка актуального прайса по почте"),
    "approve": ("Одобрение регистраций", "Открывает новым клиентам цены и заказ (если включено одобрение)"),
    "ordering_shop": ("Приём заказов для всех", "Общее расписание и кнопка «закрыть приём» для всего магазина"),
    "notify_settings": ("Получатели уведомлений", "Общие чаты и группы для заказов"),
    "company": ("Компания и оформление", "Название, логотип, цвет, контакты и тексты для клиентов"),
    "staff": ("Сотрудники", "Приглашения, роли, отключение доступа"),
    "delete": ("Удаление", "Удаление заказов и клиентов"),
    "delivery": ("Настройки доставки", "Дни доставки и самовывоза, адрес склада, подсказки клиенту при оформлении"),
    "warehouse": ("Склад: сборка заказов", "Стена заказов и сборка по позициям — без цен, сумм и контактов клиентов"),
}
DEFAULT_PERMS = {
    "owner": set(PERMS),
    "admin": set(PERMS),
    "manager": {"orders", "items", "mailing"},
    "purchasing": {"all_clients", "items", "supply", "catalog", "preorder"},
    "storekeeper": {"warehouse"},
}
EDITABLE_ROLES = ("owner", "admin", "manager", "purchasing", "storekeeper")


def role_perms(tenant: Tenant | None, role: str) -> set[str]:
    """Права роли в магазине: настройки разработчика поверх значений по умолчанию."""
    if role == "developer":
        from app.modules import PERM_MODULE, enabled

        return {p for p in PERMS if p not in PERM_MODULE or enabled(tenant, PERM_MODULE[p])} | {"dev"}
    custom = ((tenant.settings or {}).get("permissions") or {}).get(role) if tenant else None
    if isinstance(custom, dict):
        out = {k for k in PERMS if custom.get(k, k in DEFAULT_PERMS.get(role, set()))}
    else:
        out = set(DEFAULT_PERMS.get(role, set()))
    from app.modules import PERM_MODULE, enabled

    return {p for p in out if p not in PERM_MODULE or enabled(tenant, PERM_MODULE[p])}


def attach(tenant: Tenant | None, s: StaffUser | None) -> StaffUser | None:
    """Запомнить права сотрудника на время запроса (вызывается при проверке сессии и в боте)."""
    if s is not None:
        s._perms = role_perms(tenant, s.role)  # type: ignore[attr-defined]
    return s


def has(s: StaffUser | None, perm: str) -> bool:
    if s is None:
        return False
    perms = getattr(s, "_perms", None)
    if perms is None:
        perms = role_perms(None, s.role)
    return perm in perms


def is_senior(s: StaffUser) -> bool:
    return has(s, "all_clients")


def order_scope(s: StaffUser) -> list:
    """Условия выборки заказов: без права «Заказы всех менеджеров» — только заказы своих клиентов."""
    return [] if is_senior(s) else [Order.manager_id == s.id]


def customer_scope(s: StaffUser) -> list:
    if is_senior(s):
        return []
    # Кто одобряет регистрации — видит и ожидающих одобрения (они ещё ни за кем не закреплены)
    if has(s, "approve"):
        return [or_(Customer.manager_id == s.id, Customer.access == "pending")]
    return [Customer.manager_id == s.id]


def can_see_order(s: StaffUser, o: Order) -> bool:
    return is_senior(s) or o.manager_id == s.id


def can_see_customer(s: StaffUser, c: Customer) -> bool:
    return is_senior(s) or c.manager_id == s.id or (c.access == "pending" and has(s, "approve"))


def wants(s: StaffUser, event: str) -> bool:
    return bool(((s.settings or {}).get("notify") or {}).get(event, True))


def order_recipients(tenant: Tenant, staff: list[StaffUser], manager_id: int | None, event: str) -> list[str]:
    """Кому в Telegram писать о заказе: закреплённому менеджеру; если его нет (или он отключён / без Telegram) —
    старшим менеджерам и общим чатам из настроек. Закупке — только отметки по позициям."""
    active = [s for s in staff if s.is_active and s.telegram_id]
    if event == "items":
        out = [s for s in active if s.role == "purchasing" and wants(s, event)]
        mgr = next((s for s in active if s.id == manager_id), None)
        out += [mgr] if mgr and wants(mgr, event) else []
        return list(dict.fromkeys(str(s.telegram_id) for s in out))
    mgr = next((s for s in active if s.id == manager_id), None) if manager_id else None
    if mgr:
        return [str(mgr.telegram_id)] if wants(mgr, event) else []
    out = [str(s.telegram_id) for s in active if s.role in SENIOR_FOR(tenant) and wants(s, event)]
    for r in (tenant.settings or {}).get("telegram_recipients") or []:
        cid = r.get("chat_id") if isinstance(r, dict) else r
        if r and str(cid).lstrip("-").isdigit():
            out.append(str(cid))
    return list(dict.fromkeys(out))


def order_staff(tenant: Tenant, staff: list[StaffUser], manager_id: int | None, event: str) -> list[StaffUser]:
    """Кому из сотрудников это событие — по тем же правилам, что order_recipients, но без требования Telegram:
    push на устройства и резервное письмо доходят и до тех, кто Telegram не подключал.
    Закреплённый менеджер получает своё всегда (если не выключил событие); старшие — когда менеджера нет."""
    active = [s for s in staff if s.is_active]
    if event == "items":
        out = [s for s in active if s.role == "purchasing" and wants(s, event)]
        mgr = next((s for s in active if s.id == manager_id), None)
        out += [mgr] if mgr and wants(mgr, event) else []
        return list({s.id: s for s in out}.values())
    mgr = next((s for s in active if s.id == manager_id), None) if manager_id else None
    if mgr:
        return [mgr] if wants(mgr, event) else []
    return [s for s in active if s.role in SENIOR_FOR(tenant) and wants(s, event)]


def staff_chats(staff: list[StaffUser], event: str, roles=SALES) -> list[str]:
    return list(dict.fromkeys(str(s.telegram_id) for s in staff
                              if s.is_active and s.telegram_id and s.role in roles and wants(s, event)))


# ---------------- Приём заказов ----------------

DEFAULT_WINDOW = {"closed": False, "message": "", "schedule": False, "days": [0, 1, 2, 3, 4], "from": "00:00", "until": "23:59"}


def window(raw: dict | None) -> dict:
    w = {**DEFAULT_WINDOW, **(raw or {})}
    w["days"] = sorted({int(d) for d in w.get("days") or [] if 0 <= int(d) <= 6})
    return w


def _hm(s: str) -> time:
    h, _, m = (s or "0:0").partition(":")
    return time(min(int(h or 0), 23), min(int(m or 0), 59))


def _open_by_schedule(w: dict, now: datetime) -> bool:
    if not w["schedule"]:
        return True
    f, u = _hm(w["from"]), _hm(w["until"])
    t = now.time().replace(second=0, microsecond=0)  # «до 23:59» — включая всю 23:59-ю минуту
    wd = now.weekday()
    if f <= u:
        return wd in w["days"] and f <= t <= u
    # Ночное окно «с 20:00 до 06:00»: начинается в отмеченный день и заканчивается утром следующего
    return (wd in w["days"] and t >= f) or ((wd - 1) % 7 in w["days"] and t <= u)


def _next_open(w: dict, now: datetime) -> datetime | None:
    if not w["schedule"] or not w["days"]:
        return None
    for i in range(0, 8):
        d = (now + timedelta(days=i)).date()
        start = datetime.combine(d, _hm(w["from"]), tzinfo=TZ)
        if d.weekday() in w["days"] and (start > now or (i == 0 and _open_by_schedule(w, now))):
            return start
    return None


def describe(w: dict) -> str:
    if not w["schedule"]:
        return ""
    days = ", ".join(WEEKDAYS[d] for d in w["days"]) or "нет дней"
    return f"{days}, {w['from']}–{w['until']}"


def ordering_state(tenant: Tenant, manager: StaffUser | None, now: datetime | None = None) -> dict:
    """Открыт ли приём заказов для клиента: общее окно магазина (старший менеджер) и окно его менеджера."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    layers = [("shop", window((tenant.settings or {}).get("ordering")))]
    if manager and manager.is_active:
        layers.append(("manager", window((manager.settings or {}).get("ordering"))))
    for who, w in layers:
        if w["closed"] or not _open_by_schedule(w, now):
            nxt = None if w["closed"] else _next_open(w, now)
            msg = (w["message"] or "").strip() or (
                "Приём заказов временно закрыт." if w["closed"] else f"Заказы принимаются: {describe(w)}.")
            return {"open": False, "by": who, "message": msg,
                    "next_open": nxt.isoformat() if nxt else None, "schedule": describe(w)}
    return {"open": True, "by": None, "message": "", "next_open": None,
            "schedule": "; ".join(x for x in (describe(w) for _, w in layers) if x)}


def manager_filter_for(staff: StaffUser, mine: bool | None, manager_id: int | None, unassigned: bool):
    """Фильтр списка клиентов/заказов для старшего: «мои», конкретный менеджер, «без менеджера»."""
    col_o, col_c = Order.manager_id, Customer.manager_id
    if unassigned:
        return [col_o.is_(None)], [col_c.is_(None)]
    if manager_id:
        return [col_o == manager_id], [col_c == manager_id]
    if mine:
        return [col_o == staff.id], [col_c == staff.id]
    return [], []
