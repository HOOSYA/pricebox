"""Рассылка прайса: API админки и публичные ссылки из письма («Открыть прайс», «Отписаться»)."""
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, or_, select

from app.auth.service import attach, claim_email, find_identity
from app.core.audit import audit
from app.core.deps import DB, CurrentStaff, CurrentTenant, OptCustomer, rate_limit
from app.core.queue import try_enqueue
from app.core.security import token_hash, utcnow
from app.mailing import service as ms
from app.models import Customer, EmailToken, MailContact, Mailing, MailingRecipient, Order, StaffUser
from app.orders import team

router = APIRouter(prefix="/api/admin/mailing", tags=["mailing"])
public = APIRouter(prefix="/api/mail", tags=["mailing-public"])

STATUS_LABEL = {"active": "Получает", "paused": "Выключен", "unsubscribed": "Отписался", "bounced": "Адрес не существует"}


def _need(staff) -> None:
    if not team.has(staff, "mailing"):
        raise HTTPException(403, "Нет доступа к рассылке")


def _scope(staff, manager_id: int | None = None) -> list:
    """Свои адреса; видящий всех клиентов — все (или выбранного менеджера)."""
    if team.has(staff, "all_clients"):
        return [MailContact.staff_id == manager_id] if manager_id else []
    return [MailContact.staff_id == staff.id]


async def _names(db, tenant_id: int) -> dict[int, str]:
    return {s.id: (s.name or s.email) for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant_id))).scalars()}


def _out(c: MailContact, names: dict, cust: dict) -> dict:
    return {"id": c.id, "email": c.email, "name": c.name, "status": c.status, "status_label": STATUS_LABEL.get(c.status, c.status),
            "error": c.error, "sent_count": c.sent_count, "last_sent_at": c.last_sent_at, "last_visit_at": c.last_visit_at,
            "created_at": c.created_at, "manager_id": c.staff_id, "manager": names.get(c.staff_id),
            "customer": cust.get(c.customer_id) if c.customer_id else None}


async def _customers(db, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    orders = dict((await db.execute(select(Order.customer_id, func.count()).where(Order.customer_id.in_(ids))
                                    .group_by(Order.customer_id))).all())
    return {c.id: {"id": c.id, "name": c.name, "orders": orders.get(c.id, 0)}
            for c in (await db.execute(select(Customer).where(Customer.id.in_(ids)))).scalars()}


@router.get("/contacts")
async def contacts(db: DB, tenant: CurrentTenant, staff: CurrentStaff, q: str | None = Query(None, max_length=100),
                   manager_id: int | None = None):
    _need(staff)
    conds = [MailContact.tenant_id == tenant.id, *_scope(staff, manager_id)]
    if q and q.strip():
        conds.append(or_(MailContact.email.ilike(f"%{q.strip()}%"), MailContact.name.ilike(f"%{q.strip()}%")))
    rows = (await db.execute(select(MailContact).where(*conds).order_by(MailContact.created_at.desc(), MailContact.id.desc()))).scalars().all()
    names = await _names(db, tenant.id)
    cust = await _customers(db, [c.customer_id for c in rows if c.customer_id])
    active = sum(1 for c in rows if c.status == "active")
    return {"items": [_out(c, names, cust) for c in rows], "active": active, "see_all": team.has(staff, "all_clients")}


class ImportIn(BaseModel):
    text: str = Field(max_length=200_000)
    manager_id: int | None = None


@router.post("/contacts/import")
async def import_contacts(body: ImportIn, request: Request, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Вставили список — каждая найденная почта становится карточкой. Чужие адреса не перехватываются."""
    from app.auth.router import customer_by_email

    _need(staff)
    owner = staff.id
    if body.manager_id and body.manager_id != staff.id:
        if not team.has(staff, "all_clients"):
            raise HTTPException(403, "Добавлять адреса другому менеджеру может старший менеджер")
        m = await db.get(StaffUser, body.manager_id)
        if not m or m.tenant_id != tenant.id:
            raise HTTPException(404, "Менеджер не найден")
        owner = m.id
    pairs, bad = ms.parse_emails(body.text)
    if len(pairs) > 5000:
        raise HTTPException(422, "За раз — до 5000 адресов")
    existing = {c.email: c for c in (await db.execute(select(MailContact).where(
        MailContact.tenant_id == tenant.id, MailContact.email.in_([e for e, _ in pairs] or [""])))).scalars()}
    names = await _names(db, tenant.id)
    added, mine, taken = 0, 0, []
    for email, name in pairs:
        c = existing.get(email)
        if c:
            if c.staff_id == owner:
                mine += 1
                if name and not c.name:
                    c.name = name
            else:
                taken.append({"email": email, "manager": names.get(c.staff_id) or "без менеджера"})
            continue
        cust = await customer_by_email(db, tenant, email)
        db.add(MailContact(tenant_id=tenant.id, staff_id=owner, email=email, name=name or (cust.name if cust else ""),
                           customer_id=cust.id if cust else None))
        added += 1
    await audit(db, tenant.id, staff.id, "mailing.import", data={"added": added, "owner": owner}, request=request)
    await db.commit()
    return {"added": added, "already": mine, "taken": taken, "invalid": bad[:50], "invalid_count": len(bad)}


class ContactIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, pattern="^(active|paused)$")
    manager_id: int | None = None


async def _contact(db, tenant, staff, cid: int) -> MailContact:
    c = await db.get(MailContact, cid)
    if not c or c.tenant_id != tenant.id or (not team.has(staff, "all_clients") and c.staff_id != staff.id):
        raise HTTPException(404, "Адрес не найден")
    return c


@router.patch("/contacts/{cid}")
async def edit_contact(cid: int, body: ContactIn, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    _need(staff)
    c = await _contact(db, tenant, staff, cid)
    if body.name is not None:
        c.name = body.name.strip()
    if body.status:
        if c.status == "unsubscribed" and body.status == "active":
            raise HTTPException(409, "Клиент сам отписался — включить рассылку может только он, перейдя по ссылке из письма")
        c.status, c.error = body.status, None
    if body.manager_id and team.has(staff, "all_clients"):
        mgr = await db.get(StaffUser, body.manager_id)
        if not mgr or mgr.tenant_id != tenant.id:
            raise HTTPException(404, "Менеджер не найден")
        c.staff_id = mgr.id
    await db.commit()
    names = await _names(db, tenant.id)
    return _out(c, names, await _customers(db, [c.customer_id] if c.customer_id else []))


@router.delete("/contacts/{cid}", status_code=204)
async def delete_contact(cid: int, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    _need(staff)
    c = await _contact(db, tenant, staff, cid)
    await db.delete(c)
    await db.commit()


@router.get("/compose")
async def compose(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Что уйдёт: актуальный прайс, тема по умолчанию, текст прошлой рассылки, сколько получателей."""
    _need(staff)
    summary = await ms.price_summary(db, tenant)
    last = (await db.execute(select(Mailing).where(Mailing.tenant_id == tenant.id, Mailing.staff_id == staff.id)
                             .order_by(Mailing.id.desc()).limit(1))).scalar_one_or_none()
    active = (await db.execute(select(func.count()).select_from(MailContact).where(
        MailContact.tenant_id == tenant.id, MailContact.staff_id == staff.id, MailContact.status == "active"))).scalar()
    from app.core import integrations

    cfg = await integrations.get()
    return {"price": {k: v for k, v in summary.items() if k != "new"} if summary else None,
            "subject": ms.default_subject(summary, tenant),
            "text": last.text if last else "Добрый день! Отправляю актуальный прайс. Цены и наличие — по ссылке ниже, "
                                            "заказ можно оформить прямо там.",
            "recipients": active, "mail_ready": cfg.email, "test_to": ms.reply_to_of(staff) or "",
            "sending": bool(last and last.status == "sending"), "style": ms.style_of(tenant)}


class PreviewIn(BaseModel):
    text: str = Field(default="", max_length=5000)
    style: str | None = Field(default=None, pattern="^(personal|designed)$")


@router.post("/preview")
async def preview(body: PreviewIn, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    _need(staff)
    summary = await ms.price_summary(db, tenant)
    _, page = ms.render(tenant, summary, body.text, "Анна", staff.name or None, "#", "#", body.style)
    return {"html": page}


class SendIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    text: str = Field(default="", max_length=5000)
    test_to: str | None = Field(default=None, max_length=254)
    contact_ids: list[int] | None = None
    style: str | None = Field(default=None, pattern="^(personal|designed)$")

    @field_validator("subject")
    @classmethod
    def _one_line(cls, v: str) -> str:
        # тема — заголовок письма: перевод строки в ней сломал бы каждое письмо рассылки (или подставил заголовок)
        v = " ".join(v.split())
        if len(v) < 3:
            raise ValueError("Слишком короткая тема")
        return v


@router.post("/send", dependencies=[rate_limit("mailing", 30, 3600)])
async def send(body: SendIn, request: Request, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Тест себе (test_to) — сразу; рассылка — всем своим активным адресам (или выбранным) в фоне."""
    from app.auth.mailer import send_mail
    from app.core import integrations

    _need(staff)
    if not (await integrations.get()).email:
        raise HTTPException(503, "Почта не настроена — обратитесь к разработчику")
    if not tenant.current_price_version_id:
        raise HTTPException(409, "Прайс ещё не опубликован")
    summary = await ms.price_summary(db, tenant)
    if body.style and body.style != ms.style_of(tenant):  # вид письма запоминается для компании
        from sqlalchemy.orm.attributes import flag_modified
        tenant.settings = {**(tenant.settings or {}), "mailing_style": body.style}
        flag_modified(tenant, "settings")
        await db.commit()
    if body.test_to:
        to = body.test_to.strip().lower()
        if not ms.EMAIL_RE.fullmatch(to):
            raise HTTPException(422, "Проверьте адрес для теста")
        plain, page = ms.render(tenant, summary, body.text, staff.name or "", staff.name or None,
                                f"{ms.settings.public_url.rstrip('/')}/catalog", "#")
        try:
            await send_mail(to, "[Тест] " + body.subject, plain, html=page, reply_to=ms.reply_to_of(staff),
                            from_name=ms.sender_name(tenant, staff) if ms.style_of(tenant) == "personal" else None)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Почтовый сервер не принял письмо: {ms._short_error(e)[0]}") from None
        return {"test": True, "to": to}

    busy = (await db.execute(select(Mailing.id).where(Mailing.tenant_id == tenant.id, Mailing.staff_id == staff.id,
                                                       Mailing.status == "sending"))).scalar()
    if busy:
        raise HTTPException(409, "Предыдущая рассылка ещё отправляется")
    conds = [MailContact.tenant_id == tenant.id, MailContact.status == "active", MailContact.staff_id == staff.id]
    if body.contact_ids:
        conds.append(MailContact.id.in_(body.contact_ids))
    ids = (await db.execute(select(MailContact.id).where(*conds))).scalars().all()
    if not ids:
        raise HTTPException(409, "Нет адресов для рассылки — добавьте клиентов")
    m = Mailing(tenant_id=tenant.id, staff_id=staff.id, price_version_id=tenant.current_price_version_id,
                subject=body.subject.strip(), text=body.text.strip(), total=len(ids))
    db.add(m)
    await db.flush()
    db.add_all([MailingRecipient(mailing_id=m.id, contact_id=i) for i in ids])
    await audit(db, tenant.id, staff.id, "mailing.send", "mailing", m.id, {"total": len(ids)}, request)
    await db.commit()
    # очередь недоступна — рассылка уже сохранена, stale_sending дошлёт её позже
    await try_enqueue("send_mailing", m.id, _job_id=f"mailing:{m.id}")
    return await _mailing_out(db, m, await _names(db, tenant.id))


async def _mailing_out(db, m: Mailing, names: dict) -> dict:
    return {"id": m.id, "subject": m.subject, "status": m.status, "total": m.total, "sent": m.sent, "failed": m.failed,
            "created_at": m.created_at, "finished_at": m.finished_at, "by": names.get(m.staff_id)}


@router.get("/history")
async def history(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    _need(staff)
    await ms.stale_sending(db, tenant.id)
    conds = [Mailing.tenant_id == tenant.id]
    if not team.has(staff, "all_clients"):
        conds.append(Mailing.staff_id == staff.id)
    rows = (await db.execute(select(Mailing).where(*conds).order_by(Mailing.id.desc()).limit(30))).scalars().all()
    names = await _names(db, tenant.id)
    return {"items": [await _mailing_out(db, m, names) for m in rows]}


@router.get("/history/{mid}")
async def history_one(mid: int, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    _need(staff)
    m = await db.get(Mailing, mid)
    if not m or m.tenant_id != tenant.id or (not team.has(staff, "all_clients") and m.staff_id != staff.id):
        raise HTTPException(404, "Рассылка не найдена")
    rows = (await db.execute(select(MailingRecipient, MailContact).join(MailContact, MailContact.id == MailingRecipient.contact_id)
                             .where(MailingRecipient.mailing_id == m.id).order_by(MailingRecipient.id))).all()
    return {**await _mailing_out(db, m, await _names(db, tenant.id)),
            "recipients": [{"email": c.email, "name": c.name, "status": r.status, "error": r.error, "sent_at": r.sent_at,
                            "visited": bool(c.last_visit_at and r.sent_at and c.last_visit_at >= r.sent_at)} for r, c in rows]}


@router.post("/history/{mid}/stop")
async def stop(mid: int, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    _need(staff)
    m = await db.get(Mailing, mid)
    if not m or m.tenant_id != tenant.id or (not team.has(staff, "all_clients") and m.staff_id != staff.id):
        raise HTTPException(404, "Рассылка не найдена")
    if m.status == "sending":
        m.status, m.finished_at = "stopped", utcnow()
        await db.commit()
    return await _mailing_out(db, m, await _names(db, tenant.id))


@router.delete("/history/{mid}", status_code=204)
async def delete_one(mid: int, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Удалить рассылку из истории (идущую — нельзя, сначала остановить)."""
    _need(staff)
    m = await db.get(Mailing, mid)
    if not m or m.tenant_id != tenant.id or (not team.has(staff, "all_clients") and m.staff_id != staff.id):
        raise HTTPException(404, "Рассылка не найдена")
    if m.status == "sending":
        raise HTTPException(409, "Рассылка ещё идёт — сначала остановите её")
    await db.delete(m)
    await db.commit()


@router.delete("/history", status_code=204)
async def clear_history(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Очистить историю: все завершённые рассылки (свои; старшему — все)."""
    _need(staff)
    conds = [Mailing.tenant_id == tenant.id, Mailing.status != "sending"]
    if not team.has(staff, "all_clients"):
        conds.append(Mailing.staff_id == staff.id)
    await db.execute(delete(Mailing).where(*conds))
    await db.commit()


# ---------------- Ссылки из письма ----------------

class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


@public.post("/enter", dependencies=[rate_limit("mailenter", 30, 600)])
async def enter(body: TokenIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """«Открыть прайс» из письма: вход в аккаунт этой почты. Нет аккаунта — создаём и закрепляем за менеджером.
    Ссылка многоразовая (клиент открывает письмо с телефона и с компьютера), действует 3 недели."""
    from app.auth.router import _finish, _result

    t = (await db.execute(select(EmailToken).where(EmailToken.token_hash == token_hash(body.token)))).scalar_one_or_none()
    if not t or t.tenant_id != tenant.id or t.purpose != "mail" or t.expires_at < utcnow():
        raise HTTPException(400, "Ссылка устарела — откройте последнее письмо с прайсом или войдите обычным способом")
    t.used_at = t.used_at or utcnow()
    email = t.email
    contact = (await db.execute(select(MailContact).where(MailContact.tenant_id == tenant.id, MailContact.email == email))).scalar_one_or_none()
    ident = await find_identity(db, tenant, "email", email)
    if ident:
        c = await db.get(Customer, ident.customer_id)
        from app.auth.staff_link import staff_for_customer

        if await staff_for_customer(db, c, link=False):
            # Ссылка из рассылки многоразовая и пересылается вместе с письмом — в аккаунт сотрудника (а из него —
            # в управление магазином) по ней не входим
            raise HTTPException(403, "Это аккаунт сотрудника магазина — по ссылке из рассылки в него не входим. "
                                     "Войдите обычным способом.")
        await claim_email(db, ident)
    else:
        how, c = await ms.mail_login_target(db, tenant, email)
        if how == "choose":
            # В аккаунт с этой почтой по письму не входим (почту мог вписать в карточку не владелец) —
            # обычный выбор «создать новый / у меня уже есть аккаунт», как при входе по почте
            if contact:
                contact.last_visit_at = utcnow()
            return await _result(db, request, tenant, "email", email, {"email": email}, current, False)
        if how == "create":
            # Клиент из списка менеджера: менеджер его знает — цены открыты сразу, клиент закреплён за ним
            c = Customer(tenant_id=tenant.id, name=(contact.name if contact else "") or "", email=email, contacts=[],
                         manager_id=contact.staff_id if contact else None, access="approved", access_at=utcnow(),
                         access_by=contact.staff_id if contact else None)
            db.add(c)
            await db.flush()
        c = await attach(db, tenant, c, "email", email, {"email": email})
    if contact:
        contact.customer_id, contact.last_visit_at = c.id, utcnow()
        if not c.manager_id and contact.staff_id:
            c.manager_id = contact.staff_id
            from app.orders.service import adopt_orphan_orders

            await adopt_orphan_orders(db, [c.id])
    # Вход с нового устройства (пересланное письмо, чужой компьютер) — сообщение владельцу в бот или письмом
    return await _finish(db, request, tenant, c, alert=True)


@public.get("/unsubscribe")
async def unsub_info(t: str, db: DB, tenant: CurrentTenant):
    cid = ms.check_unsub(t)
    c = await db.get(MailContact, cid) if cid else None
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(404, "Ссылка недействительна")
    return {"email": c.email, "unsubscribed": c.status == "unsubscribed"}


class UnsubIn(BaseModel):
    t: str
    back: bool = False  # «Подписаться обратно»


@public.post("/unsubscribe")
async def unsubscribe(request: Request, db: DB, tenant: CurrentTenant, t: str | None = None):
    """Отписка: со страницы сайта (JSON) и в один клик из почтовика (List-Unsubscribe-Post, ?t=…)."""
    back = False
    if not t:
        try:
            data = await request.json()
            t, back = data.get("t"), bool(data.get("back"))
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "Ссылка недействительна") from None
    cid = ms.check_unsub(t or "")
    c = await db.get(MailContact, cid) if cid else None
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(404, "Ссылка недействительна")
    if back:
        # «Подписаться обратно» возвращает только того, кто отписался сам (не адрес, который не существует)
        if c.status == "unsubscribed":
            c.status = "active"
    elif c.status != "bounced":
        c.status = "unsubscribed"
    await audit(db, tenant.id, None, "mailing.resubscribe" if back else "mailing.unsubscribe", "mail_contact", c.id, {})
    await db.commit()
    return {"email": c.email, "unsubscribed": c.status != "active"}


@router.delete("/contacts", status_code=204)
async def delete_many(db: DB, tenant: CurrentTenant, staff: CurrentStaff, ids: list[int] = Query(default=[])):
    _need(staff)
    conds = [MailContact.tenant_id == tenant.id, MailContact.id.in_(ids or [0])]
    if not team.has(staff, "all_clients"):
        conds.append(MailContact.staff_id == staff.id)
    await db.execute(delete(MailContact).where(*conds))
    await db.commit()
