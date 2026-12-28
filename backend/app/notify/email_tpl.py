"""Оформление писем клиентам: единый фирменный шаблон (логотип, цвет компании, контакты в подвале).

HTML — таблицами и встроенными стилями: так письмо одинаково выглядит в Gmail, Яндекс, Mail.ru, Outlook и на телефоне.
К каждому письму — текстовая версия (её показывают почтовики без HTML и учитывают спам-фильтры).
"""
import html
import re

from app.core.brand import brand_of
from app.core.config import settings
from app.models import Tenant

e = html.escape
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
INK, TEXT, MUTED, LINE, PAGE = "#1d1719", "#3b3235", "#8b7f82", "#eee8e9", "#f4f1f0"


def _rgb(hex_: str) -> tuple[int, int, int]:
    h = hex_.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def tint(hex_: str, k: float) -> str:
    """Цвет, смешанный с белым: k=0.92 — светлый фон в тон компании."""
    r, g, b = _rgb(hex_)
    return "#%02x%02x%02x" % tuple(round(c + (255 - c) * k) for c in (r, g, b))


def base_url() -> str:
    return settings.public_url.rstrip("/")


def logo_url(b: dict) -> str | None:
    """Почтовики не показывают SVG — берём PNG-версию встроенного логотипа."""
    logo = b.get("logo")
    if not logo:
        return None
    if logo.endswith(".svg"):
        if not logo.startswith("/brand/"):
            return None
        logo = logo[:-4] + ".png"
    return logo if logo.startswith("http") else base_url() + logo


def _brand(tenant: Tenant) -> dict:
    b = brand_of(tenant)
    accent = b.get("accent") or "#7A1230"
    return {**b, "accent": accent if re.fullmatch(r"#[0-9a-fA-F]{6}", accent) else "#7A1230", "company": tenant.name or tenant.title or ""}


def header(b: dict) -> str:
    logo = logo_url(b)
    mark = (f'<img src="{e(logo)}" width="44" height="44" alt="" style="display:block;width:44px;height:44px;border-radius:12px;border:0">'
            if logo else
            f'<div style="width:44px;height:44px;border-radius:12px;background:{b["accent"]};color:#fff;font:700 20px/44px {FONT};'
            f'text-align:center">{e((b["company"] or "·")[:1].upper())}</div>')
    tag = f'<div style="font:400 13px/1.4 {FONT};color:{MUTED}">{e(b["tagline"])}</div>' if b.get("tagline") else ""
    return (f'<table role="presentation" cellpadding="0" cellspacing="0"><tr><td style="padding-right:12px">{mark}</td>'
            f'<td><div style="font:700 16px/1.3 {FONT};color:{INK}">{e(b["company"])}</div>{tag}</td></tr></table>')


def footer(b: dict, note: str = "") -> str:
    site = base_url()
    host = re.sub(r"^https?://", "", site)
    parts = [x for x in (b.get("phone"), b.get("email")) if x]
    contacts = " · ".join(
        f'<a href="tel:{e(re.sub(r"[^0-9+]", "", p))}" style="color:{MUTED};text-decoration:none">{e(p)}</a>' if p == b.get("phone")
        else f'<a href="mailto:{e(p)}" style="color:{MUTED};text-decoration:none">{e(p)}</a>' for p in parts)
    rows = [f'<b style="color:{TEXT}">{e(b["company"])}</b> · <a href="{e(site)}" style="color:{MUTED};text-decoration:none">{e(host)}</a>']
    if contacts:
        rows.append(contacts)
    if b.get("address"):
        rows.append(e(b["address"]))
    if note:
        rows.append(note)
    return "".join(f'<p style="margin:0 0 6px">{r}</p>' for r in rows)


def layout(tenant: Tenant, *, preheader: str, body: str, hero: str = "", note: str = "") -> str:
    b = _brand(tenant)
    return f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"><title>{e(b["company"])}</title></head>
<body style="margin:0;padding:0;background:{PAGE};-webkit-text-size-adjust:100%">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{PAGE}">{e(preheader)}&#847;&zwnj;&nbsp;&#847;&zwnj;&nbsp;&#847;&zwnj;&nbsp;</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAGE}"><tr><td align="center" style="padding:28px 12px 32px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px">
<tr><td style="padding:0 8px 18px">{header(b)}</td></tr>
<tr><td style="background:#ffffff;border-radius:20px;overflow:hidden;border:1px solid {LINE}">
{hero}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td style="padding:32px 32px 30px;font:400 15px/1.6 {FONT};color:{TEXT}">
{body}
</td></tr></table></td></tr>
<tr><td style="padding:20px 8px 0;font:400 12px/1.5 {FONT};color:{MUTED}">{footer(b, note)}</td></tr>
</table></td></tr></table></body></html>"""


def h1(t: str) -> str:
    return f'<h1 style="margin:0 0 16px;font:700 24px/1.25 {FONT};color:{INK};letter-spacing:-.01em">{e(t)}</h1>'


def p(t: str, *, muted: bool = False, size: int = 15) -> str:
    return f'<p style="margin:0 0 14px;font:400 {size}px/1.6 {FONT};color:{MUTED if muted else TEXT}">{e(t)}</p>'


def button(tenant: Tenant, label: str, url: str) -> str:
    a = _brand(tenant)["accent"]
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:24px 0 20px"><tr>'
            f'<td style="border-radius:12px;background:{a}">'
            f'<a href="{e(url)}" style="display:inline-block;padding:14px 28px;font:600 16px/1.2 {FONT};color:#ffffff;text-decoration:none;'
            f'border-radius:12px">{e(label)}</a></td></tr></table>')


def box(tenant: Tenant, t: str) -> str:
    a = _brand(tenant)["accent"]
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 16px"><tr>'
            f'<td style="background:{tint(a, .93)};border-radius:12px;padding:12px 16px;font:400 14px/1.5 {FONT};color:{TEXT}">{e(t)}</td></tr></table>')


def fallback(url: str) -> str:
    return (f'<p style="margin:20px 0 0;padding-top:18px;border-top:1px solid {LINE};font:400 12px/1.5 {FONT};color:{MUTED}">'
            f'Кнопка не открывается? Скопируйте ссылку в браузер:<br>'
            f'<a href="{e(url)}" style="color:{MUTED};word-break:break-all">{e(url)}</a></p>')


def action(tenant: Tenant, *, preheader: str, title: str, lines: list[str], button_label: str | None = None,
           url: str | None = None, info: str | None = None, ignore: str | None = None) -> tuple[str, str]:
    """Письмо с одним действием: заголовок, текст, кнопка, срок действия, «если это не вы»."""
    body = h1(title) + "".join(p(x) for x in lines)
    if button_label and url:
        body += button(tenant, button_label, url)
    if info:
        body += box(tenant, info)
    if ignore:
        body += p(ignore, muted=True, size=13)
    if button_label and url:
        body += fallback(url)
    company = _brand(tenant)["company"]
    plain = "\n\n".join([title, *lines, *([f"{button_label}: {url}"] if url else []), *([info] if info else []),
                         *([ignore] if ignore else []), f"— {company}\n{base_url()}"])
    return plain, layout(tenant, preheader=preheader, body=body,
                         note="Это автоматическое письмо. Если остались вопросы — ответьте на него или свяжитесь с менеджером.")


# ---------- письма клиентам

def verify_email(tenant: Tenant, url: str) -> tuple[str, str, str]:
    c = _brand(tenant)["company"]
    return (f"Подтвердите почту — {c}", *action(
        tenant, preheader="Остался один шаг — подтвердите адрес, чтобы войти.", title="Подтвердите почту",
        lines=["Здравствуйте!", f"Вы зарегистрировались в «{c}». Подтвердите адрес — и сможете войти в аккаунт."],
        button_label="Подтвердить почту", url=url, info="Ссылка действует 72 часа.",
        ignore="Если вы не регистрировались — просто проигнорируйте это письмо."))


def magic_link(tenant: Tenant, url: str) -> tuple[str, str, str]:
    c = _brand(tenant)["company"]
    return (f"Вход в «{c}»", *action(
        tenant, preheader="Ссылка для входа — действует 30 минут.", title="Вход в аккаунт",
        lines=["Здравствуйте!", f"Нажмите кнопку, чтобы войти в «{c}». Пароль не нужен."],
        button_label="Войти", url=url, info="Ссылка действует 30 минут и срабатывает один раз.",
        ignore="Если вы не запрашивали вход — просто проигнорируйте это письмо, без ссылки в аккаунт никто не попадёт."))


def reset_password(tenant: Tenant, url: str) -> tuple[str, str, str]:
    c = _brand(tenant)["company"]
    return (f"Восстановление пароля — {c}", *action(
        tenant, preheader="Задайте новый пароль по ссылке — она действует 2 часа.", title="Восстановление пароля",
        lines=["Здравствуйте!", f"Мы получили запрос на смену пароля в «{c}». Нажмите кнопку и придумайте новый пароль."],
        button_label="Задать новый пароль", url=url, info="Ссылка действует 2 часа.",
        ignore="Если вы не запрашивали смену пароля — проигнорируйте письмо, текущий пароль продолжит работать."))


def bind_email(tenant: Tenant, url: str) -> tuple[str, str, str]:
    c = _brand(tenant)["company"]
    return (f"Привязка почты — {c}", *action(
        tenant, preheader="Подтвердите, что это ваш адрес.", title="Привязка почты",
        lines=["Здравствуйте!", f"Подтвердите, что хотите привязать этот адрес к своему аккаунту в «{c}». "
               "После этого сможете входить по почте, а заказы и корзина останутся общими."],
        button_label="Привязать почту", url=url, info="Ссылка действует 24 часа.",
        ignore="Если это были не вы — просто проигнорируйте письмо."))


def new_login(tenant: Tenant, device: str, when: str, url: str) -> tuple[str, str, str]:
    """Вход в аккаунт с нового устройства (app.auth.bot_guard.notify_login)."""
    c = _brand(tenant)["company"]
    return (f"Вход в аккаунт — {c}", *action(
        tenant, preheader="В ваш аккаунт вошли с нового устройства.", title="Выполнен вход в аккаунт",
        lines=["Здравствуйте!", f"В ваш аккаунт в «{c}» вошли с нового устройства: {device}, {when}."],
        button_label="Это не я — завершить все сеансы", url=url,
        info="Кнопка закроет вход на всех устройствах — там понадобится войти заново. Ссылка действует 7 дней.",
        ignore="Если входили вы — ничего делать не нужно. Никому не пересылайте письма со ссылками для входа."))


def access_approved(tenant: Tenant, name: str = "") -> tuple[str, str, str]:
    c = _brand(tenant)["company"]
    return (f"Доступ открыт — {c}", *action(
        tenant, preheader="Цены и оформление заказа теперь доступны.", title="Доступ открыт",
        lines=[f"Здравствуйте, {name}!" if name else "Здравствуйте!",
               f"Ваш аккаунт в «{c}» одобрен: теперь вам доступны цены, наличие и оформление заказа."],
        button_label="Перейти в каталог", url=base_url() + "/catalog"))


def access_rejected(tenant: Tenant, name: str = "") -> tuple[str, str, str]:
    c = _brand(tenant)["company"]
    return (f"Регистрация — {c}", *action(
        tenant, preheader="Регистрация не подтверждена.", title="Регистрация не подтверждена",
        lines=[f"Здравствуйте, {name}!" if name else "Здравствуйте!",
               f"К сожалению, мы не смогли подтвердить вашу регистрацию в «{c}».",
               "Если это ошибка — просто ответьте на это письмо или позвоните нам, менеджер поможет."]))


STAFF_IGNORE = ("Это письмо пришло, потому что уведомление не дошло до вас ни в Telegram, ни на устройство. "
                "Подключите Telegram или включите уведомления на телефоне: Управление → Настройки → Профиль.")


def order_event(tenant: Tenant, title: str, body: str, url: str | None = None,
                ignore: str | None = None) -> tuple[str, str, str]:
    """Событие заказа письмом — когда клиенту больше некуда сообщить (нет мессенджера и push).
    title/body — обычный текст (тот же, что в push); url — путь на сайте («/orders/5») или полная ссылка."""
    c = _brand(tenant)["company"]
    title = " ".join((title or "").split())[:150] or "Новости по заказу"
    link = (base_url() + url) if url and url.startswith("/") else url
    return (f"{title} — {c}", *action(
        tenant, preheader=(body or title)[:150], title=title,
        lines=[x for x in (body or "").split("\n") if x.strip()],
        button_label="Открыть на сайте" if link else None, url=link,
        ignore=ignore or "Это письмо пришло, потому что у вас не подключены уведомления в Telegram, MAX или в приложении. "
                         "Подключите их в профиле — будет быстрее."))
