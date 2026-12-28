"""ИП клиента: «Моя организация» в профиле, приглашения людей на адреса, просмотр у менеджера.

Приглашение: одноразовая ссылка /org-invite#<токен> — токен во фрагменте (не уходит в логи прокси и Referer),
сайт передаёт его в теле POST. В БД — только хеш, срок 7 дней. Принять может существующий или новый аккаунт.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.audit import audit
from app.core.config import settings
from app.core.deps import DB, CurrentCustomer, CurrentTenant, OptCustomer, SalesStaff, rate_limit
from app.core.security import expires_in, new_token, token_hash, utcnow
from app.customers import orgs
from app.models import Customer, CustomerOrg, CustomerOrgInvite, CustomerOrgMember

me = APIRouter(prefix="/api/me/org", tags=["org"])
invite = APIRouter(prefix="/api/org-invite", tags=["org"])
admin = APIRouter(prefix="/api/admin", tags=["admin-org"])


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    inn: str | None = Field(default=None, max_length=20)


class InviteIn(BaseModel):
    label: str = Field(default="", max_length=200)  # кому: «Ольга, магазин на Мира»
    point_ids: list[int] = Field(default_factory=list, max_length=200)
    all_points: bool = False


class MemberIn(BaseModel):
    point_ids: list[int] = Field(default_factory=list, max_length=200)
    all_points: bool = False


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class TransferIn(BaseModel):
    member_id: int


class DissolveIn(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=200)


async def _ctx(db, customer) -> orgs.Ctx:
    ctx = await orgs.ctx_of(db, customer.id)
    if not ctx:
        raise HTTPException(404, "Вы не состоите в организации")
    return ctx


async def _owner(db, customer) -> orgs.Ctx:
    ctx = await _ctx(db, customer)
    if not ctx.is_owner:
        raise HTTPException(403, "Это может только владелец ИП")
    return ctx


def _invite_out(i: CustomerOrgInvite) -> dict:
    return {"id": i.id, "label": i.label, "point_ids": i.point_ids or [], "all_points": i.all_points,
            "created_at": i.created_at, "expires_at": i.expires_at}


async def _my_view(db, ctx: orgs.Ctx) -> dict:
    d = await orgs.org_view(db, ctx.org, ctx=ctx)
    if ctx.is_owner:
        d["invites"] = [_invite_out(i) for i in (await db.execute(select(CustomerOrgInvite).where(
            CustomerOrgInvite.org_id == ctx.org.id, CustomerOrgInvite.used_at.is_(None),
            CustomerOrgInvite.revoked_at.is_(None), CustomerOrgInvite.expires_at > utcnow())
            .order_by(CustomerOrgInvite.id.desc()))).scalars()]
    return d


# ---------------- Клиент: моя организация ----------------

@me.get("")
async def my_org(db: DB, customer: CurrentCustomer):
    ctx = await orgs.ctx_of(db, customer.id)
    return {"org": await _my_view(db, ctx) if ctx else None}


@me.post("", status_code=201)
async def create_my_org(body: OrgIn, db: DB, customer: CurrentCustomer):
    """«Я — ИП/юрлицо, у меня несколько точек»: аккаунт становится владельцем организации."""
    await orgs.create_org(db, customer, body.name, body.inn)
    await db.commit()
    return {"org": await _my_view(db, await _ctx(db, customer))}


@me.patch("")
async def edit_my_org(body: OrgIn, db: DB, customer: CurrentCustomer):
    ctx = await _owner(db, customer)
    ctx.org.name, ctx.org.inn = body.name.strip(), (body.inn or "").strip() or None
    await db.commit()
    return {"org": await _my_view(db, ctx)}


@me.post("/invites", status_code=201, dependencies=[rate_limit("org_invite", 30, 3600)])
async def create_invite(body: InviteIn, db: DB, customer: CurrentCustomer):
    ctx = await _owner(db, customer)
    active = (await db.execute(select(CustomerOrgInvite.id).where(
        CustomerOrgInvite.org_id == ctx.org.id, CustomerOrgInvite.used_at.is_(None),
        CustomerOrgInvite.revoked_at.is_(None), CustomerOrgInvite.expires_at > utcnow()))).scalars().all()
    if len(active) >= orgs.MAX_INVITES:
        raise HTTPException(409, f"Не больше {orgs.MAX_INVITES} неиспользованных приглашений — отзовите старые")
    pts = {p.id for p in await orgs.org_points(db, ctx.org.id)}
    if set(body.point_ids) - pts:
        raise HTTPException(422, "Адрес не из вашей организации")
    if not body.all_points and not body.point_ids:
        raise HTTPException(422, "Выберите адреса или «все адреса»")
    token = new_token()
    inv = CustomerOrgInvite(tenant_id=ctx.org.tenant_id, org_id=ctx.org.id, token_hash=token_hash(token),
                            label=body.label.strip(), point_ids=sorted(set(body.point_ids)), all_points=body.all_points,
                            created_by=customer.id, expires_at=expires_in(days=orgs.INVITE_DAYS))
    db.add(inv)
    await db.commit()
    return {**_invite_out(inv), "url": settings.public_url.rstrip("/") + f"/org-invite#{token}", "days": orgs.INVITE_DAYS}


@me.delete("/invites/{iid}")
async def revoke_invite(iid: int, db: DB, customer: CurrentCustomer):
    ctx = await _owner(db, customer)
    inv = await db.get(CustomerOrgInvite, iid)
    if not inv or inv.org_id != ctx.org.id:
        raise HTTPException(404, "Приглашение не найдено")
    if not inv.used_at and not inv.revoked_at:
        inv.revoked_at = utcnow()
        await db.commit()
    return {"org": await _my_view(db, ctx)}


async def _member_of(db, ctx: orgs.Ctx, mid: int) -> CustomerOrgMember:
    m = await db.get(CustomerOrgMember, mid)
    if not m or m.org_id != ctx.org.id:
        raise HTTPException(404, "Участник не найден")
    return m


@me.put("/members/{mid}")
async def edit_member(mid: int, body: MemberIn, db: DB, customer: CurrentCustomer):
    """Владелец раздаёт адреса: конкретные или «отвечает за все адреса»."""
    ctx = await _owner(db, customer)
    m = await _member_of(db, ctx, mid)
    if m.role == "owner":
        raise HTTPException(422, "Владелец видит все адреса")
    await orgs.set_member_points(db, ctx.org, m, body.point_ids)
    m.all_points = body.all_points
    await db.commit()
    return {"org": await _my_view(db, ctx)}


@me.delete("/members/{mid}")
async def drop_member(mid: int, db: DB, customer: CurrentCustomer):
    ctx = await _owner(db, customer)
    m = await _member_of(db, ctx, mid)
    if m.role == "owner":
        raise HTTPException(422, "Владельца убрать нельзя")
    await orgs.remove_member(db, m)
    await db.commit()
    return {"org": await _my_view(db, ctx)}


@me.post("/leave")
async def leave_org(db: DB, customer: CurrentCustomer):
    ctx = await _ctx(db, customer)
    if ctx.is_owner:
        raise HTTPException(422, "Владелец не может выйти из своей организации")
    await orgs.remove_member(db, ctx.member)
    await db.commit()
    return {"org": None}


@me.post("/transfer")
async def transfer_my_org(body: TransferIn, request: Request, db: DB, customer: CurrentCustomer):
    """Передать владение ИП другому участнику (только текущий владелец)."""
    ctx = await _owner(db, customer)
    m = await _member_of(db, ctx, body.member_id)
    if m.role == "owner":
        raise HTTPException(422, "Это уже владелец")
    await orgs.transfer_owner(db, ctx.org, m)
    await audit(db, customer.tenant_id, None, "org.transfer", "customer", customer.id,
                {"org": ctx.org.id, "from": customer.id, "to": m.customer_id}, request)
    await db.commit()
    return {"org": await _my_view(db, ctx)}


@me.delete("")
async def dissolve_my_org(body: DissolveIn, request: Request, db: DB, customer: CurrentCustomer):
    """Распустить ИП (только владелец): участники перестают быть участниками, заказы и переписка остаются."""
    ctx = await _owner(db, customer)
    await orgs.dissolve_org(db, ctx.org, body.confirm_name)
    await audit(db, customer.tenant_id, None, "org.dissolve", "customer", customer.id,
                {"org": ctx.org.id, "name": ctx.org.name}, request)
    await db.commit()
    return {"org": None}


# ---------------- Приглашение ----------------

async def _find_invite(db, tenant, token: str, lock: bool = False) -> CustomerOrgInvite:
    q = select(CustomerOrgInvite).where(CustomerOrgInvite.token_hash == token_hash(token))
    if lock:
        q = q.with_for_update()
    inv = (await db.execute(q)).scalar_one_or_none()
    if not inv or inv.tenant_id != tenant.id:
        raise HTTPException(404, "Приглашение не найдено")
    if inv.revoked_at or inv.used_at:
        raise HTTPException(410, "Приглашение уже использовано или отозвано — попросите новое")
    if inv.expires_at <= utcnow():
        raise HTTPException(410, "Срок приглашения истёк — попросите новое")
    return inv


@invite.post("/preview", dependencies=[rate_limit("org_invite_view", 30, 300)])
async def preview(body: TokenIn, db: DB, tenant: CurrentTenant, customer: OptCustomer):
    inv = await _find_invite(db, tenant, body.token)
    org = await db.get(CustomerOrg, inv.org_id)
    owner = await db.get(Customer, org.owner_customer_id) if org else None
    pts = {p.id: p for p in await orgs.org_points(db, inv.org_id)}
    mine = await orgs.org_id_of(db, customer.id) if customer else None
    return {"org": org.name if org else "", "owner": (owner.name if owner else "") or "Владелец",
            "label": inv.label, "all_points": inv.all_points,
            "points": [orgs.point_brief(pts[i]) for i in inv.point_ids or [] if i in pts],
            "expires_at": inv.expires_at, "already_member": bool(mine)}


@invite.post("/accept", dependencies=[rate_limit("org_invite", 30, 300)])
async def accept(body: TokenIn, request: Request, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    inv = await _find_invite(db, tenant, body.token, lock=True)
    org = await db.get(CustomerOrg, inv.org_id)
    if not org:
        raise HTTPException(404, "Организация не найдена")
    await orgs.join(db, org, customer, inv.point_ids or [], inv.all_points)
    inv.used_at, inv.used_by = utcnow(), customer.id
    await audit(db, tenant.id, None, "org.join", "customer", customer.id, {"org": org.id, "invite": inv.id}, request)
    await db.commit()
    return {"org": await _my_view(db, await _ctx(db, customer))}


# ---------------- Менеджер: просмотр состава ИП ----------------

async def _cust(db, tenant, staff, cid: int) -> Customer:
    from app.orders.admin import _customer

    return await _customer(db, tenant, cid, staff)


@admin.get("/customers/{cid}/org")
async def customer_org(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Состав ИП и адреса — только просмотр: людей приглашает и раздаёт адреса владелец ИП."""
    c = await _cust(db, tenant, staff, cid)
    ctx = await orgs.ctx_of(db, c.id)
    return {"org": await orgs.org_view(db, ctx.org, staff=True) if ctx else None}


@admin.post("/customers/{cid}/org", status_code=201)
async def make_org(cid: int, body: OrgIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Менеджер превращает клиента во владельца ИП; людей тот приглашает сам из профиля."""
    c = await _cust(db, tenant, staff, cid)
    org = await orgs.create_org(db, c, body.name, body.inn)
    await audit(db, tenant.id, staff.id, "org.create", "customer", c.id, {"org": org.id}, request)
    await db.commit()
    return {"org": await orgs.org_view(db, org, staff=True)}


@admin.post("/customers/{cid}/org/transfer")
async def transfer_org(cid: int, body: TransferIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Менеджер передаёт владение ИП другому участнику — те же права, что у просмотра/создания ИП."""
    c = await _cust(db, tenant, staff, cid)
    ctx = await orgs.ctx_of(db, c.id)
    if not ctx:
        raise HTTPException(404, "У клиента нет организации")
    m = await _member_of(db, ctx, body.member_id)
    old_owner = ctx.org.owner_customer_id
    await orgs.transfer_owner(db, ctx.org, m)
    await audit(db, tenant.id, staff.id, "org.transfer", "customer", c.id,
                {"org": ctx.org.id, "from": old_owner, "to": m.customer_id}, request)
    await db.commit()
    return {"org": await orgs.org_view(db, ctx.org, staff=True)}


@admin.delete("/customers/{cid}/org")
async def dissolve_org(cid: int, body: DissolveIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Менеджер распускает ИП клиента: заказы и переписка остаются у авторов, участники — обычные клиенты."""
    c = await _cust(db, tenant, staff, cid)
    ctx = await orgs.ctx_of(db, c.id)
    if not ctx:
        raise HTTPException(404, "У клиента нет организации")
    await orgs.dissolve_org(db, ctx.org, body.confirm_name)
    await audit(db, tenant.id, staff.id, "org.dissolve", "customer", c.id,
                {"org": ctx.org.id, "name": ctx.org.name}, request)
    await db.commit()
    return {"org": None}
