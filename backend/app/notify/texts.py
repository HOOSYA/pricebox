"""Тексты и кнопки ботов: значения по умолчанию и правки компании.

Правки хранятся в tenants.settings["bot_texts"] = {ключ: текст}. Пустое значение — «как было».
Модуль может дать свои тексты по умолчанию (точка встраивания bot_texts) — пока он включён.
Подстановки — {имя}; неизвестные остаются как есть. HTML: только <b>, <i>, <u>, <s>, <code>.
"""
import re
import time

from app import modules
from app.models import Tenant

# Ограничения Telegram
LIMITS = {"button": 64, "text": 3500, "command": 256, "about": 512, "short": 120}


# ключ: (группа, подпись, вид, значение по умолчанию, переменные)
TEXTS: dict[str, tuple[str, str, str, str, dict]] = {
    # --- Меню клиента
    "menu.catalog": ("menu", "Открыть каталог", "button", "🛒 Открыть каталог", {}),
    "menu.new": ("menu", "Новинки", "button", "✨ Новинки", {}),
    "menu.orders": ("menu", "Мои заказы", "button", "📋 Мои заказы", {}),
    "menu.talk": ("menu", "Написать менеджеру", "button", "💬 Написать менеджеру", {}),
    "menu.sub_on": ("menu", "Уведомления включены", "button", "🔔 Уведомления: вкл", {}),
    "menu.sub_off": ("menu", "Уведомления выключены", "button", "🔕 Уведомления: выкл", {}),
    "menu.phone": ("menu", "Мой телефон", "button", "📱 Мой телефон", {}),
    "menu.open_price": ("menu", "Открыть прайс (в ответах бота)", "button", "🛒 Открыть прайс", {}),
    "menu.all_new": ("menu", "Все новинки в прайсе", "button", "✨ Все новинки в прайсе", {}),
    # --- Приветствие
    "start.message": ("start", "Приветствие", "text",
                      "<b>{company}</b>{tagline}\n\nЗдравствуйте, {name}!\n\n{price}\n\n"
                      "Фото, цены и наличие — в каталоге. Соберите заказ, и менеджер свяжется с вами.\n\n"
                      "<i>Ищете что-то конкретное? Просто напишите название товара.</i>",
                      {"name": "", "manager": "", "price": ""}),
    "start.price": ("start", "Блок «Прайс»: прайс есть", "text", "Свежее поступление от <b>{date}</b>\n{positions}",
                    {"date": "", "positions": ""}),
    "start.no_price": ("start", "Блок «Прайс»: прайса ещё нет", "text", "Прайс скоро появится — пришлю, как только он будет готов.", {}),
    "start.link": ("start", "Дописывается новым клиентам", "text",
                   "Уже заказывали на сайте? Откройте там «Профиль → Способы входа → Telegram» — "
                   "заказы и корзина будут общими.", {}),
    # --- Ответы бота
    "reply.no_orders": ("reply", "Заказов нет", "text", "Заказов пока нет. Откройте прайс и соберите первый.", {}),
    "reply.not_found": ("reply", "Поиск: ничего не нашлось", "text",
                        "По запросу «{q}» ничего нет в актуальном прайсе.\nПопробуйте короче или спросите менеджера.", {"q": ""}),
    "reply.no_new": ("reply", "Новинок нет", "text", "В этом поступлении новинок нет — загляните в прайс.", {}),
    "reply.hidden_prices": ("reply", "Цены скрыты до одобрения", "text",
                            "<i>Цены и заказ откроются, когда менеджер одобрит ваш аккаунт.</i>", {}),
    "reply.talk": ("reply", "Написать менеджеру", "text",
                   "✍️ Напишите вопрос — передам менеджеру. Можно приложить фото.\nОтвет придёт сюда же.",
                   {"name": "", "manager": ""}),
    "talk.btn_end": ("reply", "Кнопка «Завершить»", "button", "Завершить", {}),
    "reply.talk_sent": ("reply", "Сообщение передано", "text", "✅ Передал менеджеру. Ответ придёт сюда.", {}),
    "reply.talk_end": ("reply", "Переписка завершена", "text",
                       "Хорошо! Если появятся вопросы — пишите /start → «Написать менеджеру».", {}),
    "reply.talk_fail": ("reply", "Менеджер недоступен", "text",
                        "Не получилось передать сообщение — менеджер пока не подключил Telegram. "
                        "Оформите заказ в прайсе, и с вами свяжутся.", {}),
    "reply.sub_on": ("reply", "Подписка включена", "text", "🔔 Пришлю сообщение, когда выйдет новый прайс.", {}),
    "reply.sub_off": ("reply", "Подписка выключена", "text", "🔕 Уведомления о новом поступлении выключены.", {}),
    "reply.phone": ("reply", "Запрос телефона", "text",
                    "📱 Нажмите кнопку ниже — номер подставится в заказы, менеджер сможет перезвонить.", {}),
    # --- Заказы
    "order.accepted": ("order", "Заказ принят", "text", "Заказ <b>№{number}</b> принят менеджером.", {"number": "", "total": "", "manager": ""}),
    "order.awaiting": ("order", "Ждёт подтверждения клиента", "text",
                       "Заказ <b>№{number}</b> ожидает вашего подтверждения — менеджер свяжется с вами.", {"number": "", "total": "", "manager": ""}),
    "order.assembled": ("order", "Заказ собран", "text", "Заказ <b>№{number}</b> собран.", {"number": "", "total": "", "manager": ""}),
    "order.done": ("order", "Заказ завершён", "text", "Заказ <b>№{number}</b> завершён.", {"number": "", "total": "", "manager": ""}),
    "order.done_rate": ("order", "Заказ завершён + просьба оценить", "text",
                        "Заказ <b>№{number}</b> завершён. Спасибо!\nОцените, пожалуйста, заказ — это помогает нам работать лучше. "
                        "Если что-то не так, напишите в чат заказа.", {"number": "", "total": "", "manager": ""}),
    "order.cancelled": ("order", "Заказ отменён", "text", "Заказ <b>№{number}</b> отменён.", {"number": "", "total": "", "manager": ""}),
    "order.rated_good": ("order", "После оценки 4–5", "text", "Будем рады видеть вас снова!", {}),
    "order.rated_bad": ("order", "После оценки 1–3", "text",
                        "Если что-то пошло не так — напишите в чат заказа, менеджер разберётся.", {}),
    "order.btn_question": ("order", "Кнопка «Вопрос по заказу»", "button", "💬 Вопрос по заказу", {}),
    "order.btn_cancel": ("order", "Кнопка «Отменить заказ»", "button", "✖️ Отменить заказ", {}),
    # --- Новый прайс и доступ
    "price.new": ("price", "Сообщение подписчикам", "text",
                  "🆕 <b>Новое поступление от {date}</b>\n\n{count} позиций в актуальном прайсе{new}.\nЦены и наличие уже обновлены.",
                  {"date": "", "count": "", "new": ""}),
    "price.btn": ("price", "Кнопка «Смотреть прайс»", "button", "🛒 Смотреть прайс", {}),
    "price.btn_unsub": ("price", "Кнопка «Отписаться»", "button", "🔕 Отписаться", {}),
    "access.approved": ("price", "Аккаунт одобрен", "text",
                        "✅ <b>Доступ открыт!</b>\n\nВаш аккаунт в «{company}» одобрен — цены и оформление заказа теперь доступны.", {}),
    "access.rejected": ("price", "Регистрация отклонена", "text",
                        "К сожалению, регистрация в «{company}» не подтверждена. Если это ошибка — напишите менеджеру.", {}),
    # --- Профиль бота в Telegram (применяется кнопкой «Обновить в Telegram»)
    "bot.menu_button": ("profile", "Кнопка меню чата", "button", "Каталог", {}),
    "bot.about": ("profile", "Описание (видно до «Старт»)", "about",
                  "{company} — актуальный оптовый прайс с фото, ценами и наличием.\n\n"
                  "• Свежие поступления и новинки\n• Заказ в пару касаний\n• Связь с менеджером прямо в чате", {}),
    "bot.short": ("profile", "Короткое описание (в профиле)", "short",
                  "Оптовый прайс: фото, цены, заказ в пару касаний", {}),
    "cmd.start": ("profile", "Команда /start", "command", "Главное меню", {}),
    "cmd.novinki": ("profile", "Команда /novinki", "command", "Новинки поступления", {}),
    "cmd.orders": ("profile", "Команда /orders", "command", "Мои заказы", {}),
    "cmd.manager": ("profile", "Команда /manager", "command", "Написать менеджеру", {}),
    "cmd.subscribe": ("profile", "Команда /subscribe", "command", "Уведомления о новом поступлении", {}),
    "bot.staff_about": ("profile", "Описание бота сотрудников", "about",
                        "Рабочий бот сотрудников «{company}».\n\n• Новые заказы и смена статусов\n"
                        "• Сообщения клиентов — отвечайте прямо здесь\n• Вход в админку одной кнопкой", {}),
    "bot.staff_short": ("profile", "Короткое описание бота сотрудников", "short",
                        "Заказы и сообщения клиентов для менеджеров «{company}»", {}),
    # --- MAX: прежнее отдельное приветствие. Бот MAX теперь показывает общее (start.message); ключ оставлен,
    # чтобы не ломались сохранённые настройки, в редакторе его нет.
    "max.welcome": ("max", "Приветствие в MAX", "text",
                    "<b>{company}</b>{tagline}\n\nАктуальный прайс с фото и ценами — на сайте. Соберите заказ, и менеджер свяжется с вами.",
                    {}),
}
GROUPS = {"menu": "Меню и кнопки", "start": "Приветствие (/start)", "reply": "Ответы бота", "order": "Заказы",
          "price": "Новый прайс и доступ", "profile": "Профиль бота в Telegram", "max": "MAX"}

# Поля для подстановки: имя → (подпись в редакторе, пояснение). GLOBAL — доступны в любом тексте.
VARS: dict[str, tuple[str, str]] = {
    "company": ("Компания", "Название компании из настроек"),
    "tagline": ("Чем занимаетесь", "« · оптовые продажи» — из настроек компании, пусто, если не задано"),
    "phone": ("Телефон компании", "Из настроек компании"),
    "site": ("Сайт", "Адрес сайта"),
    "name": ("Имя клиента", "Как клиент подписан в Telegram или MAX"),
    "manager": ("Менеджер клиента", "Имя закреплённого менеджера; пусто, если не назначен"),
    "price": ("Блок «Прайс»", "Дата поступления и число позиций — или «прайс скоро появится»"),
    "date": ("Дата прайса", "Дата последнего поступления"),
    "positions": ("Позиции", "«366 позиций · 12 новинок»"),
    "count": ("Число позиций", "Сколько позиций в прайсе"),
    "new": ("Новинки", "«, новинок — 12» или пусто"),
    "q": ("Запрос", "Что искал клиент"),
    "number": ("Номер заказа", ""),
    "total": ("Сумма заказа", ""),
}
GLOBAL = ("company", "tagline", "phone", "site")
PLAIN_KINDS = ("button", "command", "about", "short")


def vars_of(key: str) -> list[str]:
    return list(GLOBAL) + [v for v in TEXTS[key][4] if v not in GLOBAL]


# Клавиатуры. Сетку главного меню компания перестраивает сама (settings["bot_layout"]["menu"]).
# «menu.sub» — одна кнопка с двумя подписями: menu.sub_on / menu.sub_off.
MENU_BUTTONS = ("menu.catalog", "menu.new", "menu.orders", "menu.talk", "menu.sub", "menu.phone")
MENU_DEFAULT = [["menu.catalog"], ["menu.new", "menu.orders"], ["menu.talk"], ["menu.sub", "menu.phone"]]
MENU_REQUIRED = ("menu.catalog",)
ROW_MAX = 3


def menu_layout(tenant: Tenant | None) -> list[list[str]]:
    rows = ((tenant.settings or {}).get("bot_layout") or {}).get("menu") if tenant else None
    return rows or MENU_DEFAULT


def check_layout(rows) -> str | None:
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        return "Неверная сетка кнопок"
    flat = [b for r in rows for b in r]
    if any(b not in MENU_BUTTONS for b in flat) or len(set(flat)) != len(flat):
        return "Неверная сетка кнопок"
    if any(len(r) > ROW_MAX for r in rows):
        return f"В ряду — не больше {ROW_MAX} кнопок"
    if any(b not in flat for b in MENU_REQUIRED):
        return "Кнопку каталога скрыть нельзя"
    return None


# Экраны редактора: сообщение, кнопки под ним (ключи; «*текст» — неизменяемая кнопка; "@menu" — сетка меню)
# и связанные тексты того же сценария.
STARS = [["*★", "*★★", "*★★★"], ["*★★★★", "*★★★★★"]]
SCREENS: list[dict] = [
    {"key": "start", "group": "Главное", "title": "Приветствие", "hint": "Ответ на /start и главное меню — одинаково в Telegram и MAX",
     "message": "start.message", "kb": "@menu", "parts": ["start.price", "start.no_price", "start.link"]},
    {"key": "talk", "group": "Общение", "title": "Написать менеджеру", "hint": "Клиент нажал «Написать менеджеру»",
     "message": "reply.talk", "kb": [["talk.btn_end"]], "parts": ["reply.talk_sent", "reply.talk_end", "reply.talk_fail"]},
    {"key": "phone", "group": "Общение", "title": "Запрос телефона", "hint": "Кнопка «Мой телефон»",
     "message": "reply.phone", "kb": [["*📱 Отправить номер"], ["*Отмена"]], "parts": []},
    {"key": "search", "group": "Каталог", "title": "Поиск без результата", "hint": "Клиент написал название, ничего не нашлось",
     "message": "reply.not_found", "kb": [["menu.talk"], ["menu.open_price"]], "parts": ["reply.hidden_prices"]},
    {"key": "new", "group": "Каталог", "title": "Новинок нет", "hint": "Кнопка «Новинки», когда новинок нет",
     "message": "reply.no_new", "kb": [["menu.open_price"]], "parts": ["menu.all_new"]},
    {"key": "orders", "group": "Заказы", "title": "Мои заказы", "hint": "Когда заказов ещё нет",
     "message": "reply.no_orders", "kb": [["menu.open_price"]], "parts": ["order.btn_cancel", "order.btn_question"]},
    {"key": "o_accepted", "group": "Заказы", "title": "Заказ принят", "hint": "", "message": "order.accepted", "kb": [], "parts": []},
    {"key": "o_awaiting", "group": "Заказы", "title": "Ждёт подтверждения", "hint": "", "message": "order.awaiting", "kb": [], "parts": []},
    {"key": "o_assembled", "group": "Заказы", "title": "Заказ собран", "hint": "", "message": "order.assembled", "kb": [], "parts": []},
    {"key": "o_done", "group": "Заказы", "title": "Заказ завершён", "hint": "С просьбой оценить, если включены отзывы",
     "message": "order.done_rate", "kb": STARS, "parts": ["order.done", "order.rated_good", "order.rated_bad"]},
    {"key": "o_cancelled", "group": "Заказы", "title": "Заказ отменён", "hint": "", "message": "order.cancelled", "kb": [], "parts": []},
    {"key": "price", "group": "Рассылка", "title": "Новое поступление", "hint": "Подписчикам, когда опубликован прайс",
     "message": "price.new", "kb": [["price.btn"], ["price.btn_unsub"]], "parts": []},
    {"key": "sub", "group": "Рассылка", "title": "Подписка", "hint": "Кнопка уведомлений в меню",
     "message": "reply.sub_on", "kb": [], "parts": ["reply.sub_off"]},
    {"key": "approved", "group": "Доступ", "title": "Аккаунт одобрен", "hint": "Если включено одобрение регистраций",
     "message": "access.approved", "kb": [["menu.catalog"]], "parts": []},
    {"key": "rejected", "group": "Доступ", "title": "Регистрация отклонена", "hint": "", "message": "access.rejected", "kb": [], "parts": []},
    {"key": "profile", "group": "Профиль бота", "title": "Бот для клиентов", "hint": "Описание, кнопка меню и команды в Telegram",
     "message": None, "kb": [], "profile": "client",
     "parts": ["bot.about", "bot.short", "bot.menu_button", "cmd.start", "cmd.novinki", "cmd.orders", "cmd.manager", "cmd.subscribe"]},
    {"key": "profile_staff", "group": "Профиль бота", "title": "Бот для сотрудников", "hint": "Описание в Telegram",
     "message": None, "kb": [], "profile": "staff", "parts": ["bot.staff_about", "bot.staff_short"]},
]
ALLOWED_TAGS = {"b", "i", "u", "s", "code"}
_VAR = re.compile(r"\{(\w+)\}")
_TAG = re.compile(r"<(/?)([a-zA-Z]+)[^>]*>")


def default_of(tenant: Tenant | None, key: str) -> str:
    for texts in modules.hooks(tenant, "bot_texts"):
        if key in texts:
            return texts[key]
    return TEXTS[key][3]


def overrides(tenant: Tenant | None) -> dict:
    return ((tenant.settings or {}).get("bot_texts") or {}) if tenant else {}


def global_vars(tenant: Tenant | None) -> dict:
    """Сырые (неэкранированные) значения полей, доступных в любом тексте."""
    if not tenant:
        return {"company": "", "tagline": "", "phone": "", "site": ""}
    from app.core.brand import brand_of
    from app.core.config import settings

    b = brand_of(tenant)
    return {"company": tenant.name or tenant.title or "", "tagline": f" · {b['tagline']}" if b.get("tagline") else "",
            "phone": b.get("phone") or "", "site": settings.public_url.rstrip("/")}


_html_esc = lambda v: v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731


def render(tenant: Tenant | None, key: str, **vars) -> str:
    """Текст компании (или по умолчанию) с подстановками. Переданные значения подставляются как есть —
    экранируйте их заранее, если текст уходит с parse_mode=HTML; общие поля (компания, телефон…) экранируются здесь."""
    tpl = overrides(tenant).get(key) or default_of(tenant, key)
    html = TEXTS[key][2] not in PLAIN_KINDS
    vals = {k: (_html_esc(v) if html else v) for k, v in global_vars(tenant).items()}
    vals.update({k: str(v) for k, v in vars.items()})
    out = _VAR.sub(lambda m: vals.get(m.group(1), m.group(0)), tpl)
    if any(vals.get(n) == "" for n in _VAR.findall(tpl)):  # пустое поле — без «Здравствуйте, !» и лишних пробелов
        out = re.sub(r"[ \t]*,[ \t]*([!?.])", r"\1", out)
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


_cache: tuple[float, Tenant | None] = (0.0, None)


async def T(key: str, **vars) -> str:
    """То же, что render, для компании по умолчанию (бот обслуживает одну компанию). Кэш — 30 секунд."""
    global _cache
    if time.monotonic() - _cache[0] > 30:
        from app.core.db import SessionLocal
        from app.notify.bot import default_tenant

        async with SessionLocal() as db:
            t = await default_tenant(db)
            if t:
                db.expunge(t)
        _cache = (time.monotonic(), t)
    return render(_cache[1], key, **vars)


def drop_cache() -> None:
    global _cache
    _cache = (0.0, None)


def validate(key: str, value: str) -> str | None:
    """Ошибка или None."""
    _, label, kind, _, _ = TEXTS[key]
    limit = LIMITS[kind]
    if len(value) > limit:
        return f"«{label}»: не длиннее {limit} символов"
    allowed = vars_of(key)
    unknown = sorted({m for m in _VAR.findall(value) if m not in allowed})
    if unknown:
        return f"«{label}»: поле {', '.join(VARS.get(u, (u,))[0] for u in unknown)} здесь недоступно"
    if kind in PLAIN_KINDS and _TAG.search(value):
        return f"«{label}»: оформление (жирный, курсив) здесь не поддерживается"
    if kind not in PLAIN_KINDS and re.search(r"[<>]", _TAG.sub("", value)):
        return f"«{label}»: знаки < и > пишите как &lt; и &gt;"
    stack = []
    for close, tag in _TAG.findall(value):
        tag = tag.lower()
        if tag not in ALLOWED_TAGS:
            return f"«{label}»: можно только жирный, курсив, подчёркнутый, зачёркнутый и моноширинный"
        if close:
            if not stack or stack.pop() != tag:
                return f"«{label}»: оформление закрыто не по порядку"
        else:
            stack.append(tag)
    if stack:
        return f"«{label}»: оформление не закрыто"
    return None


def company_vars(tenant: Tenant) -> dict:
    """{company} и {tagline} — HTML-экранированные (оставлено для совместимости: render подставляет их сам)."""
    g = global_vars(tenant)
    return {"company": _html_esc(g["company"]), "tagline": _html_esc(g["tagline"])}
