"""Рассылка прайса по почте: текст письма, персональные ссылки, отправка в фоне.

В каждом письме — личная ссылка «Открыть прайс»: по ней клиент сразу входит в свой аккаунт
(если аккаунта нет — он создаётся и закрепляется за менеджером), и ссылка «Отписаться».
Письма уходят по одному с паузой — так почтовый сервер reg.ru не режет отправку, а почтовики не считают её спамом.
"""
import asyncio
import hashlib
import hmac
import html
import logging
import re
from datetime import timedelta

from sqlalchemy import func, select, update

from app.catalog import showcase
from app.catalog.public import media_url
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.queue import uninterrupted
from app.core.security import expires_in, new_token, token_hash, utcnow
from app.models import EmailToken, MailContact, Mailing, MailingRecipient, PriceItem, PriceVersion, Product, StaffUser, Tenant

log = logging.getLogger(__name__)

LINK_DAYS = 21          # личная ссылка из письма действует 3 недели
PAUSE_S = 3.0           # пауза между письмами
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def parse_emails(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Адреса из любого вставленного текста: через запятую, пробел, с новой строки, «Имя <почта>», из Excel.
    Возвращает [(почта, имя)] без повторов и список строк, где почту найти не удалось."""
    found: dict[str, str] = {}
    bad: list[str] = []
    for raw in re.split(r"[\n;]+", text or ""):
        line = raw.strip()
        if not line:
            continue
        emails = EMAIL_RE.findall(line)
        if not emails:
            bad.append(line[:100])
            continue
        # «Иван Петров <ivan@x.ru>» или «Иван Петров, ivan@x.ru» — имя рядом с единственной почтой
        name = ""
        if len(emails) == 1:
            name = re.sub(r"[<>\"',;:\t|]+", " ", EMAIL_RE.sub("", line)).strip()
            name = " ".join(name.split())[:200]
        for e in emails:
            e = e.strip(".").lower()
            if e not in found or (name and not found[e]):
                found[e] = name
    return list(found.items()), bad


def unsub_token(contact_id: int) -> str:
    sig = hmac.new((settings.secrets_key or settings.telegram_webhook_secret or "flowerdash").encode(),
                   f"unsub:{contact_id}".encode(), hashlib.sha256).hexdigest()[:24]
    return f"{contact_id}.{sig}"


def check_unsub(token: str) -> int | None:
    cid, _, _ = (token or "").partition(".")
    return int(cid) if cid.isdigit() and hmac.compare_digest(unsub_token(int(cid)), token) else None


def ru_date(d) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}" if d else ""


async def price_summary(db, tenant: Tenant) -> dict | None:
    v = await db.get(PriceVersion, tenant.current_price_version_id) if tenant.current_price_version_id else None
    if not v:
        return None
    count = (await db.execute(select(func.count()).select_from(PriceItem).join(Product, Product.id == PriceItem.product_id)
                              .where(PriceItem.version_id == v.id, Product.hidden.is_(False)))).scalar() or 0
    r = showcase.rank(v.id)  # витрина: разные виды, с фото вперёд — а не первые по алфавиту
    new = (await db.execute(select(Product, PriceItem).join(PriceItem, PriceItem.product_id == Product.id).join(r, r.c.pid == Product.id)
                            .where(PriceItem.version_id == v.id, Product.hidden.is_(False), PriceItem.is_new.is_(True))
                            .order_by(*showcase.order(r)).limit(6))).all()
    base = settings.public_url.rstrip("/")
    items = []
    for p, pi in new:
        img = p.images[0] if p.images else None
        url = media_url(((img.variants or {}).get("thumb") or img.storage_key)) if img and not img.is_placeholder else None
        items.append({"title": p.title, "image": (base + url) if url and url.startswith("/") else url})
    day = v.published_at.date() if v.published_at else v.price_date
    return {"version_id": v.id, "date": day, "date_text": ru_date(day), "items": count,
            "new_count": (v.stats or {}).get("new", 0), "new": items}


def default_subject(summary: dict | None, tenant: Tenant) -> str:
    if summary and summary["date_text"]:
        return f"Актуальный прайс на {summary['date_text']} — {tenant.name or tenant.title}"
    return f"Актуальный прайс — {tenant.name or tenant.title}"


STYLES = ("personal", "designed")


def style_of(tenant: Tenant) -> str:
    """Вид письма: personal — как обычное письмо от менеджера (Gmail чаще кладёт во «Входящие»),
    designed — оформленное, с баннером и фото новинок (Gmail обычно кладёт в «Промоакции»)."""
    st = (tenant.settings or {}).get("mailing_style")
    return st if st in STYLES else "personal"


def render_personal(tenant: Tenant, summary: dict | None, text: str, name: str, manager: str | None,
                    link: str, unsub: str) -> tuple[str, str]:
    """Письмо от менеджера в оформлении компании: шапка с логотипом, текст от первого лица, одна кнопка,
    подпись менеджера. Без баннера «Рассылка» и плитки фото — по ним Gmail относит письмо к рекламе."""
    from app.core.brand import brand_of
    from app.notify import email_tpl as et

    e = html.escape
    brand = tenant.name or tenant.title or ""
    phone = (brand_of(tenant).get("phone") or "").strip()
    accent = et._brand(tenant)["accent"]
    hello = f"Здравствуйте, {name}!" if name else "Здравствуйте!"
    paras = [x.strip() for x in (text or "").strip().split("\n") if x.strip()]
    stat = ""
    if summary:
        stat = (f"Прайс на {summary['date_text']}: " if summary["date_text"] else "В прайсе ") + f"{summary['items']} позиций" \
            + (f", новых — {summary['new_count']}" if summary["new_count"] else "") + "."
    sign = [x for x in (manager, f"менеджер, {brand}" if manager and brand else brand, phone) if x]
    plain = "\n\n".join([hello, *paras, *([stat] if stat else []),
                          f"Прайс и заказ: {link}\n(ссылка личная — откроется сразу ваш аккаунт)",
                          "\n".join(sign)]) + f"\n\n—\nНе присылать прайс: {unsub}"

    body = et.p(hello) + "".join(et.p(x) for x in paras)
    if stat:
        body += et.p(stat)
    body += et.button(tenant, "Открыть прайс", link)
    body += et.p("Ссылка личная — по ней сразу откроется ваш аккаунт, можно оформить заказ.", muted=True, size=13)
    if summary and summary["new"]:
        names = ", ".join(it["title"] for it in summary["new"][:4])
        more = summary["new_count"] - min(4, len(summary["new"]))
        body += et.p(f"Из новинок: {names}" + (f" и ещё {more}." if more > 0 else "."), size=14)
    if manager:
        initial = e(manager.strip()[:1].upper())
        tel = re.sub(r"[^0-9+]", "", phone)
        body += (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:26px 0 0;border-top:1px solid {et.LINE};'
                 f'padding-top:18px;width:100%"><tr><td style="padding:18px 14px 0 0;width:44px;vertical-align:top">'
                 f'<div style="width:44px;height:44px;border-radius:22px;background:{et.tint(accent, .88)};color:{accent};'
                 f'font:700 18px/44px {et.FONT};text-align:center">{initial}</div></td>'
                 f'<td style="padding-top:18px;font:400 14px/1.45 {et.FONT};color:{et.TEXT}">'
                 f'<b style="color:{et.INK}">{e(manager)}</b><br><span style="color:{et.MUTED}">Ваш менеджер · {e(brand)}</span>'
                 + (f'<br><a href="tel:{e(tel)}" style="color:{accent};text-decoration:none">{e(phone)}</a>' if phone else "")
                 + f'<br><span style="color:{et.MUTED};font-size:13px">На это письмо можно просто ответить.</span></td></tr></table>')
    page = et.layout(tenant, preheader=stat or "Актуальный прайс", body=body,
                     note=f'Вы получили письмо, потому что работаете с «{e(brand)}». '
                          f'<a href="{e(unsub)}" style="color:{et.MUTED}">Не присылать прайс</a>')
    return plain, page


def render(tenant: Tenant, summary: dict | None, text: str, name: str, manager: str | None,
           link: str, unsub: str, style: str | None = None) -> tuple[str, str]:
    """(text, html) письма. HTML — таблицами и встроенными стилями: так его одинаково показывают все почтовики."""
    if (style or style_of(tenant)) == "personal":
        return render_personal(tenant, summary, text, name, manager, link, unsub)
    brand = tenant.name or tenant.title or ""
    hello = f"Здравствуйте, {name}!" if name else "Здравствуйте!"
    lines = [hello, ""]
    if text.strip():
        lines += [text.strip(), ""]
    if summary:
        lines.append(f"В прайсе {summary['items']} позиций" + (f", новых — {summary['new_count']}" if summary["new_count"] else "") + ".")
    lines += ["", f"Открыть прайс: {link}", "Ссылка личная — по ней вы сразу попадёте в свой аккаунт и сможете оформить заказ.", ""]
    if manager:
        lines.append(f"Ваш менеджер: {manager}. На это письмо можно просто ответить.")
    lines += ["", f"Не хотите получать прайс? Отписаться: {unsub}"]
    plain = "\n".join(lines)

    from app.notify import email_tpl as et

    e = html.escape
    accent = et._brand(tenant)["accent"]
    body = et.p(hello) + "".join(et.p(x) for x in text.strip().split("\n") if x.strip())
    body += et.button(tenant, "Открыть прайс и заказать", link)
    body += et.p("Ссылка личная: по ней вы сразу попадёте в свой аккаунт и сможете оформить заказ.", muted=True, size=13)
    if summary and summary["new"] and not any(it["image"] for it in summary["new"]):
        items = "".join(f'<tr><td style="padding:5px 10px 5px 0;width:8px;vertical-align:top"><div style="width:6px;height:6px;margin-top:8px;'
                        f'border-radius:3px;background:{accent}"></div></td><td style="padding:3px 0;font:400 14px/1.5 {et.FONT};color:{et.TEXT}">'
                        f'{e(it["title"])}</td></tr>' for it in summary["new"])
        more = summary["new_count"] - len(summary["new"])
        body += (f'<p style="margin:24px 0 6px;font:600 12px/1.4 {et.FONT};color:{et.MUTED};text-transform:uppercase;letter-spacing:.08em">'
                 'Новинки поступления</p><table role="presentation" cellpadding="0" cellspacing="0" width="100%">' + items + "</table>"
                 + (f'<p style="margin:6px 0 0;font:400 13px/1.5 {et.FONT};color:{et.MUTED}">и ещё {more} — в прайсе</p>' if more > 0 else ""))
    elif summary and summary["new"]:
        cells = []
        for it in summary["new"]:
            img = (f'<img src="{e(it["image"])}" width="56" height="56" alt="" style="display:block;width:56px;height:56px;'
                   f'border-radius:12px;object-fit:cover;border:0">' if it["image"] else
                   f'<div style="width:56px;height:56px;border-radius:12px;background:{et.tint(accent, .9)}"></div>')
            cells.append(f'<tr><td style="padding:6px 14px 6px 0;width:56px">{img}</td>'
                         f'<td style="padding:6px 0;font:400 14px/1.4 {et.FONT};color:{et.TEXT}">{e(it["title"])}</td></tr>')
        body += (f'<p style="margin:24px 0 6px;font:600 12px/1.4 {et.FONT};color:{et.MUTED};text-transform:uppercase;letter-spacing:.08em">'
                 'Новинки поступления</p><table role="presentation" cellpadding="0" cellspacing="0" width="100%">' + "".join(cells) + "</table>")
    if manager:
        body += (f'<p style="margin:24px 0 0;padding-top:18px;border-top:1px solid {et.LINE};font:400 14px/1.5 {et.FONT};color:{et.TEXT}">'
                 f'Ваш менеджер — <b>{e(manager)}</b>. На это письмо можно просто ответить.</p>')
    stats = ""
    if summary:
        stats = (f'<p style="margin:12px 0 0;font:400 15px/1.4 {et.FONT};color:#ffffff">'
                 f'{"Поступление " + e(summary["date_text"]) + " · " if summary["date_text"] else ""}{summary["items"]} позиций'
                 + (f' · {summary["new_count"]} новых' if summary["new_count"] else "") + "</p>")
    hero = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td style="background:{accent};padding:28px 32px">'
            f'<p style="margin:0;font:600 12px/1.4 {et.FONT};color:{et.tint(accent, .75)};text-transform:uppercase;letter-spacing:.1em">Рассылка</p>'
            f'<p style="margin:8px 0 0;font:700 28px/1.15 Georgia,\'Times New Roman\',serif;color:#ffffff">Актуальный прайс</p>{stats}</td></tr></table>')
    page = et.layout(tenant, preheader=(f"{summary['items']} позиций" + (f", новых — {summary['new_count']}" if summary["new_count"] else "")) if summary else "Актуальный прайс",
                     body=body, hero=hero,
                     note=f'Вы получили письмо, потому что работаете с «{e(brand)}». <a href="{e(unsub)}" style="color:{et.MUTED}">Отписаться от рассылки</a>')
    return plain, page


async def personal_link(db, tenant: Tenant, email: str) -> str:
    token = new_token()
    db.add(EmailToken(tenant_id=tenant.id, email=email, purpose="mail", token_hash=token_hash(token),
                      expires_at=expires_in(days=LINK_DAYS)))
    return f"{settings.public_url.rstrip('/')}/m/{token}"


def unsub_link(contact_id: int) -> str:
    return f"{settings.public_url.rstrip('/')}/unsubscribe?t={unsub_token(contact_id)}"


def reply_to_of(staff: StaffUser | None) -> str | None:
    """Ответ на письмо — менеджеру, если у него настоящая почта."""
    e = (staff.email or "").lower() if staff else ""
    return e if EMAIL_RE.fullmatch(e) and not e.endswith((".local", ".test", "@demo", "@example.com")) else None


async def send_one(db, tenant: Tenant, contact: MailContact, mailing: Mailing, summary: dict | None,
                   staff: StaffUser | None) -> None:
    from app.auth.mailer import send_mail

    link = await personal_link(db, tenant, contact.email)
    unsub = unsub_link(contact.id)
    plain, page = render(tenant, summary, mailing.text, contact.name, (staff.name or None) if staff else None, link, unsub)
    await db.commit()  # токен ссылки сохранён до отправки
    one_click = f"{settings.public_url.rstrip('/')}/api/mail/unsubscribe?t={unsub_token(contact.id)}"
    personal = style_of(tenant) == "personal"
    # Письмо от менеджера — его именем («Татьяна · Цветомания»), адрес тот же. Заголовок отписки оставляем:
    # без него почтовые фильтры (reg.ru, Gmail) охотнее считают рассылку спамом
    await send_mail(contact.email, mailing.subject, plain, html=page, reply_to=reply_to_of(staff),
                    from_name=sender_name(tenant, staff) if personal else None,
                    headers={"List-Unsubscribe": f"<{one_click}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})


def sender_name(tenant: Tenant, staff: StaffUser | None) -> str:
    """«Татьяна · Цветомания» — имя отправителя в почте для личного письма."""
    brand = " ".join((tenant.name or tenant.title or "").split())
    who = " ".join((staff.name or "").split()).split(" ")[0] if staff else ""
    # имя — в заголовок From: без переводов строк и управляющих символов (иначе письмо не соберётся)
    name = f"{who} · {brand}" if who and brand else (who or brand)
    return "".join(ch for ch in name if ch.isprintable())[:120]


def _short_error(e: Exception) -> tuple[str, bool]:
    """(текст для менеджера, адрес точно не существует). «Не существует» — только если сервер
    отверг именно получателя (RCPT) с кодом 550/551/553 или явным «нет такого ящика»;
    отказ на этапе отправки текста (спам-фильтр, лимиты) контакт не блокирует."""
    import aiosmtplib
    code = getattr(e, "code", None)
    msg = (getattr(e, "message", None) or str(e) or type(e).__name__).strip()
    unknown = re.search(r"does not exist|no such user|user unknown|unknown user|mailbox unavailable|"
                        r"invalid mailbox|no mailbox|not found", msg, re.I)
    if isinstance(e, aiosmtplib.SMTPRecipientsRefused):
        errs = list(getattr(e, "recipients", []) or [])
        if errs:
            return _short_error(errs[0])
    if isinstance(e, aiosmtplib.SMTPRecipientRefused) and (code in (550, 551, 553) or unknown):
        return "Адрес не существует", True
    if isinstance(e, aiosmtplib.SMTPResponseException):
        kind = "Сервер отклонил письмо" if (code or 0) >= 500 else "Временная ошибка почты"
        return f"{kind} ({code}): {msg}"[:300], False
    if isinstance(e, (aiosmtplib.SMTPConnectError, aiosmtplib.SMTPServerDisconnected, aiosmtplib.SMTPTimeoutError,
                      OSError, asyncio.TimeoutError)):
        return f"Нет связи с почтовым сервером: {msg}"[:300], False
    return msg[:300], False


def is_transient(e: Exception) -> bool:
    """Сбой, после которого письмо стоит повторить: нет связи с сервером, таймаут, ответ 4xx («попробуйте позже»,
    лимит отправки reg.ru). Отказ 5xx и «адрес не существует» — окончательные."""
    import aiosmtplib

    if isinstance(e, aiosmtplib.SMTPRecipientsRefused):
        errs = list(getattr(e, "recipients", []) or [])
        return bool(errs) and all(is_transient(x) for x in errs)
    if isinstance(e, aiosmtplib.SMTPResponseException):
        return 400 <= (getattr(e, "code", 0) or 0) < 500
    return isinstance(e, (aiosmtplib.SMTPConnectError, aiosmtplib.SMTPServerDisconnected, aiosmtplib.SMTPTimeoutError,
                          OSError, asyncio.TimeoutError))


RETRY_PAUSES = (30, 120, 300)  # почтовый сервер недоступен: ждём и повторяем то же письмо


async def run_mailing(mailing_id: int) -> None:
    """Задача воркера: отправить всем, кто ещё в очереди. Можно перезапускать — продолжит с места остановки."""
    async with SessionLocal() as db:
        m = await db.get(Mailing, mailing_id)
        if not m or m.status != "sending":
            return
        tenant = await db.get(Tenant, m.tenant_id)
        staff = await db.get(StaffUser, m.staff_id) if m.staff_id else None
        summary = await price_summary(db, tenant)
        while True:
            m = await db.get(Mailing, mailing_id, populate_existing=True)
            if m.status != "sending":
                return
            r = (await db.execute(select(MailingRecipient).where(MailingRecipient.mailing_id == m.id,
                                                                 MailingRecipient.status == "queued")
                                  .order_by(MailingRecipient.id).limit(1))).scalar_one_or_none()
            if not r:
                m.status, m.finished_at = "done", utcnow()
                await db.commit()
                return
            c = await db.get(MailContact, r.contact_id)
            if not c or c.status != "active":
                r.status = "skipped"
                await db.commit()
                continue
            owner = await db.get(StaffUser, c.staff_id) if c.staff_id else staff

            async def one(m=m, r=r, c=c, owner=owner, last=False) -> bool:
                """True — временный сбой, письмо осталось в очереди и будет повторено."""
                try:
                    await send_one(db, tenant, c, m, summary, owner or staff)
                    r.status, r.sent_at = "sent", utcnow()
                    c.sent_count, c.last_sent_at, c.error = c.sent_count + 1, utcnow(), None
                    m.sent += 1
                except Exception as e:  # noqa: BLE001
                    err, gone = _short_error(e)
                    log.warning("рассылка %s: %s не отправлено: %s | %r", m.id, c.email, err, e)
                    if not gone and not last and is_transient(e):
                        return True  # получатель остаётся «в очереди» (изменений в сессии нет — токен ссылки уже сохранён)
                    r.status, r.error = "failed", err
                    c.error = err
                    if gone:
                        c.status = "bounced"
                    m.failed += 1
                await db.commit()
                return False

            # Сервер почты недоступен (сеть, лимит reg.ru) — не «сжигаем» весь список ошибками за минуту,
            # а ждём и повторяем то же письмо; после нескольких неудач — ошибка у этого адреса, идём дальше.
            for pause in (*RETRY_PAUSES, None):
                # перезапуск воркера посреди письма: письмо дойдёт и будет отмечено — после перезапуска второй раз не уйдёт
                if not await uninterrupted(one(last=pause is None)):
                    break
                await asyncio.sleep(pause)
                m = await db.get(Mailing, mailing_id, populate_existing=True)
                if m.status != "sending":  # остановили, пока ждали
                    return
                r = await db.get(MailingRecipient, r.id, populate_existing=True)
                c = await db.get(MailContact, r.contact_id, populate_existing=True)
                if not c or r.status != "queued":
                    break
            await asyncio.sleep(PAUSE_S)


async def stale_sending(db, tenant_id: int) -> None:
    """Рассылка «зависла» (воркер перезапускали) — дошлём остаток."""
    from app.core.queue import try_enqueue

    rows = (await db.execute(select(Mailing.id).where(
        Mailing.tenant_id == tenant_id, Mailing.status == "sending",
        Mailing.created_at < utcnow() - timedelta(minutes=5)))).scalars().all()
    for mid in rows:
        await try_enqueue("send_mailing", mid, _job_id=f"mailing:{mid}")


async def mark_visit(db, tenant_id: int, email: str) -> None:
    await db.execute(update(MailContact).where(MailContact.tenant_id == tenant_id, MailContact.email == email)
                     .values(last_visit_at=utcnow()))


async def mail_login_target(db, tenant: Tenant, email: str) -> tuple[str, object]:
    """Куда ведёт «Открыть прайс» для почты без своего способа входа «email».

    ("login", клиент) — войти в существующий аккаунт; ("create", None) — аккаунтов с этой почтой нет, создаём;
    ("choose", None) — обычный выбор «создать / у меня уже есть аккаунт».
    Почту в карточку клиента может вписать менеджер — а письмо тогда придёт ему. Поэтому в чужой аккаунт по ней
    входим, только если почте можно верить: у аккаунта нет ни одного способа входа (заведён в CRM/из рассылки)
    и он не связан с сотрудником, или эту почту подтвердил сам провайдер входа аккаунта (то же правило, что
    login_customer_by_email во входе по ссылке)."""
    from sqlalchemy import or_

    from app.auth.service import identities_of
    from app.auth.staff_link import staff_for_customer
    from app.models import Customer

    rows = (await db.execute(select(Customer).where(
        Customer.tenant_id == tenant.id,
        or_(func.lower(Customer.email) == email, Customer.contacts.contains([{"kind": "email", "value": email}])),
    ).order_by(Customer.id).limit(2))).scalars().all()
    if not rows:
        return "create", None
    if len(rows) > 1:  # несколько аккаунтов — не угадываем
        return "choose", None
    c = rows[0]
    ids = await identities_of(db, c)
    if any(str((i.data or {}).get("email") or "").lower() == email for i in ids):
        return "login", c
    if not ids and not await staff_for_customer(db, c, link=False):
        return "login", c
    return "choose", None

