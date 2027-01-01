"""ИП (организация клиента) с несколькими адресами и людьми на адресах.

Модель:
  CustomerOrg        — ИП: название, ИНН, владелец (аккаунт клиента), менеджер магазина (= менеджер владельца).
  CustomerOrgMember  — человек в ИП: owner | member; all_points — «отвечает за все адреса».
  CustomerPoint      — адрес ИП: org_id задан, customer_id = владелец. Участнику адреса раздаёт владелец
                       (CustomerOrgMemberPoint).
  Order.org_id / point_id — заказ ИП и адрес, для которого он оформлен; chat_in_common — ветка заказа видна в общем чате.
  OrderMessage.org_id — переписка ИП: без order_id — общий чат ИП, с order_id — ветка заказа.

Видимость (проверяется только здесь — во всех ручках через эти функции):
  владелец и «все адреса» — все заказы, ветки и адреса ИП; человек на адресе — заказы и ветки своих адресов
  и свои заказы; общий чат ИП видят все участники (и ветки заказов с флагом «в общем чате» — только сообщения).
Цены: скидка ИП — персональная скидка владельца (её ставит менеджер в карточке владельца), она действует
для всех участников. Менеджер ИП — менеджер владельца; при вступлении и смене менеджера он переносится на участников.
Обычные клиенты (без ИП) работают как раньше: функции возвращают None/«свой» фильтр.
"""
import json
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import Integer, String, and_, cast, delete, false, func, literal, literal_column, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Customer, CustomerOrg, CustomerOrgInvite, CustomerOrgMember, CustomerOrgMemberPoint, CustomerPoint, Order, OrderMessage,
)

INVITE_DAYS = 7
MAX_MEMBERS = 50
MAX_INVITES = 20
ROLES = {"owner": "Владелец", "member": "Сотрудник"}


@dataclass
class Ctx:
    org: CustomerOrg
    member: CustomerOrgMember
    point_ids: set[int] = field(default_factory=set)

    @property
    def is_owner(self) -> bool:
        return self.member.role == "owner"

    @property
    def full(self) -> bool:
        """Видит всё по ИП: владелец или «отвечает за все адреса»."""
        return self.is_owner or bool(self.member.all_points)


async def ctx_of(db: AsyncSession, customer_id: int | None) -> Ctx | None:
    if not customer_id:
        return None
    m = (await db.execute(select(CustomerOrgMember).where(CustomerOrgMember.customer_id == customer_id))).scalar_one_or_none()
    if not m:
        return None
    org = await db.get(CustomerOrg, m.org_id)
    if not org:
        return None
    pts = set((await db.execute(select(CustomerOrgMemberPoint.point_id).where(
        CustomerOrgMemberPoint.member_id == m.id))).scalars())
    return Ctx(org, m, pts)


async def org_id_of(db: AsyncSession, customer_id: int | None) -> int | None:
    if not customer_id:
        return None
    return await db.scalar(select(CustomerOrgMember.org_id).where(CustomerOrgMember.customer_id == customer_id))


# ---------------- Видимость заказов и адресов ----------------

def order_cond(customer_id: int, ctx: Ctx | None):
    """Условие выборки заказов, которые видит клиент: свои + (для ИП) заказы его адресов или все заказы ИП."""
    own = Order.customer_id == customer_id
    if not ctx:
        return own
    if ctx.full:
        return or_(own, Order.org_id == ctx.org.id)
    if ctx.point_ids:
        return or_(own, and_(Order.org_id == ctx.org.id, Order.point_id.in_(sorted(ctx.point_ids))))
    return own


def can_see_order(customer_id: int, ctx: Ctx | None, o: Order) -> bool:
    if o.customer_id == customer_id:
        return True
    if not ctx or o.org_id != ctx.org.id:
        return False
    return ctx.full or (o.point_id is not None and o.point_id in ctx.point_ids)


def can_act_on_order(customer_id: int, ctx: Ctx | None, o: Order) -> bool:
    """Отменить, решить по замене: автор заказа или тот, кто видит всё ИП (владелец, «все адреса»)."""
    return o.customer_id == customer_id or bool(ctx and ctx.full and o.org_id == ctx.org.id)


def can_toggle_common(ctx: Ctx | None, o: Order) -> bool:
    return bool(ctx and ctx.full and o.org_id == ctx.org.id)


async def visible_order(db: AsyncSession, customer: Customer, oid: int, *, lock: bool = False) -> tuple[Order, Ctx | None]:
    q = select(Order).where(Order.id == oid)
    if lock:
        q = q.with_for_update()
    o = (await db.execute(q)).scalar_one_or_none()
    ctx = await ctx_of(db, customer.id)
    if not o or o.tenant_id != customer.tenant_id or not can_see_order(customer.id, ctx, o):
        raise HTTPException(404, "Заказ не найден")
    return o, ctx


def points_cond(customer_id: int, ctx: Ctx | None):
    """Адреса, доступные клиенту: обычному — свои; в ИП — адреса ИП (все или назначенные)."""
    alive = CustomerPoint.archived.is_(False)
    if not ctx:
        return and_(CustomerPoint.customer_id == customer_id, alive)
    if ctx.full:
        return and_(CustomerPoint.org_id == ctx.org.id, alive)
    if not ctx.point_ids:
        return false()
    return and_(CustomerPoint.org_id == ctx.org.id, CustomerPoint.id.in_(sorted(ctx.point_ids)), alive)


async def org_points(db: AsyncSession, org_id: int) -> list[CustomerPoint]:
    return list((await db.execute(select(CustomerPoint).where(CustomerPoint.org_id == org_id, CustomerPoint.archived.is_(False))
                                  .order_by(CustomerPoint.id))).scalars())


# ---------------- Чаты ИП ----------------

def in_common_orders(org_id: int):
    return select(Order.id).where(Order.org_id == org_id, Order.chat_in_common.is_(True))


def common_cond(org_id: int, *, legacy_customer_ids: list[int] | None = None):
    """Общий чат ИП: сообщения без заказа + ветки заказов с флагом «в общем чате».
    legacy_customer_ids — личная переписка до вступления в ИП (видна автору и менеджеру)."""
    cond = and_(OrderMessage.org_id == org_id,
                or_(OrderMessage.order_id.is_(None), OrderMessage.order_id.in_(in_common_orders(org_id))))
    if legacy_customer_ids:
        cond = or_(cond, and_(OrderMessage.org_id.is_(None), OrderMessage.customer_id.in_(legacy_customer_ids)))
    return cond


def visible_msgs_cond(customer_id: int, ctx: Ctx):
    """Все сообщения ИП, которые видит участник: общий чат + ветки видимых ему заказов + своя старая переписка."""
    visible_orders = select(Order.id).where(order_cond(customer_id, ctx))
    return or_(
        and_(OrderMessage.org_id == ctx.org.id,
             or_(OrderMessage.order_id.is_(None), OrderMessage.order_id.in_(visible_orders),
                 OrderMessage.order_id.in_(in_common_orders(ctx.org.id)))),
        and_(OrderMessage.org_id.is_(None), OrderMessage.customer_id == customer_id),
    )


def thread_cond(customer_id: int, ctx: Ctx, thread: int | None):
    """thread: None/0 — общий чат ИП, иначе id заказа (ветка). Видимость ветки проверяет вызывающий."""
    if thread:
        return OrderMessage.order_id == thread
    return common_cond(ctx.org.id, legacy_customer_ids=[customer_id])


def _unread_expr(reads: dict):
    """Непрочитанное участником: у сообщений ИП — id больше его отметки по ветке (у каждого своя),
    у старой личной переписки — как раньше, по read_at."""
    key = cast(func.coalesce(OrderMessage.order_id, 0), String)
    seen = func.coalesce(cast(cast(literal(json.dumps({k: int(v) for k, v in (reads or {}).items()})), JSONB)
                              .op("->>")(key), Integer), 0)
    return or_(and_(OrderMessage.org_id.is_not(None), OrderMessage.id > seen),
               and_(OrderMessage.org_id.is_(None), OrderMessage.read_at.is_(None)))


async def unread_by_thread(db: AsyncSession, customer_id: int, ctx: Ctx) -> dict[int, int]:
    """{0: общий чат, order_id: ветка} — непрочитанные ответы магазина для участника ИП.
    Сообщения веток «в общем чате» считаются и в ветке, и попадают в общий чат при чтении."""
    k = func.coalesce(OrderMessage.order_id, literal_column("0")).label("k")
    rows = (await db.execute(
        select(k, func.count())
        .where(visible_msgs_cond(customer_id, ctx), OrderMessage.author.in_(["staff", "system"]),
               _unread_expr(ctx.member.reads))
        .group_by(k))).all()
    res = {int(k): int(n) for k, n in rows}
    # личная переписка до ИП и ветки «в общем чате» показываются в общем чате
    common = set((await db.execute(in_common_orders(ctx.org.id))).scalars())
    visible = set((await db.execute(select(Order.id).where(order_cond(customer_id, ctx)))).scalars())
    out: dict[int, int] = {}
    for k, n in res.items():
        if k == 0 or k in common or k not in visible:
            out[0] = out.get(0, 0) + n
        if k and k in visible:
            out[k] = out.get(k, 0) + n
    return out


async def unread_total(db: AsyncSession, customer_id: int, ctx: Ctx) -> int:
    return await db.scalar(select(func.count()).where(
        visible_msgs_cond(customer_id, ctx), OrderMessage.author.in_(["staff", "system"]),
        _unread_expr(ctx.member.reads))) or 0


async def mark_seen(db: AsyncSession, ctx: Ctx, rows: list[OrderMessage]) -> bool:
    """Запомнить прочитанное участником (по веткам) и поставить «прочитано» у ответов магазина."""
    reads = dict(ctx.member.reads or {})
    changed = False
    for m in rows:
        if m.org_id is None:
            continue
        k = str(m.order_id or 0)
        if int(reads.get(k, 0)) < m.id:
            reads[k] = m.id
            changed = True
    if changed:
        ctx.member.reads = reads
    from app.core.security import utcnow

    ids = [m.id for m in rows if m.author in ("staff", "system") and m.read_at is None]
    if ids:
        await db.execute(update(OrderMessage).where(OrderMessage.id.in_(ids)).values(read_at=utcnow()))
    return changed or bool(ids)


async def mark_thread_seen(db: AsyncSession, ctx: Ctx, order_id: int) -> None:
    """Прочитана ветка заказа целиком (страница заказа)."""
    last = await db.scalar(select(func.max(OrderMessage.id)).where(OrderMessage.order_id == order_id))
    if last and int((ctx.member.reads or {}).get(str(order_id), 0)) < last:
        ctx.member.reads = {**(ctx.member.reads or {}), str(order_id): last}


async def unread_orders(db: AsyncSession, customer_id: int, ctx: Ctx, order_ids: list[int]) -> dict[int, int]:
    if not order_ids:
        return {}
    rows = (await db.execute(select(OrderMessage.order_id, func.count()).where(
        OrderMessage.order_id.in_(order_ids), OrderMessage.author.in_(["staff", "system"]),
        _unread_expr(ctx.member.reads)).group_by(OrderMessage.order_id))).all()
    return dict(rows)


# ---------------- Кому уведомление и события ----------------

async def order_audience(db: AsyncSession, o: Order) -> list[int]:
    """Кто из клиентов получает ответы магазина по заказу: автор, владелец, «все адреса», люди этого адреса. Без дублей."""
    out = [o.customer_id] if o.customer_id else []
    if not o.org_id:
        return out
    rows = (await db.execute(
        select(CustomerOrgMember.customer_id).where(
            CustomerOrgMember.org_id == o.org_id,
            or_(CustomerOrgMember.role == "owner", CustomerOrgMember.all_points.is_(True),
                CustomerOrgMember.id.in_(select(CustomerOrgMemberPoint.member_id).where(
                    CustomerOrgMemberPoint.point_id == o.point_id)) if o.point_id else false()))
        .order_by(CustomerOrgMember.id))).scalars()
    for cid in rows:
        if cid not in out:
            out.append(cid)
    return out


async def org_audience(db: AsyncSession, org_id: int) -> list[int]:
    """Все участники ИП (общий чат)."""
    return list((await db.execute(select(CustomerOrgMember.customer_id).where(CustomerOrgMember.org_id == org_id)
                                  .order_by(CustomerOrgMember.id))).scalars())


async def member_ids(db: AsyncSession, org_id: int) -> list[int]:
    return await org_audience(db, org_id)


# ---------------- Создание, вступление, синхронизация ----------------

async def create_org(db: AsyncSession, owner: Customer, name: str, inn: str | None = None) -> CustomerOrg:
    """Сделать клиента владельцем ИП. Его адреса, заказы и переписка становятся адресами, заказами и общим чатом ИП
    (старые заказы — с перепиской в общем чате, как было)."""
    if await org_id_of(db, owner.id):
        raise HTTPException(409, "Вы уже состоите в организации")
    org = CustomerOrg(tenant_id=owner.tenant_id, name=name.strip()[:200], inn=(inn or "").strip() or None,
                      owner_customer_id=owner.id, manager_id=owner.manager_id)
    db.add(org)
    await db.flush()
    db.add(CustomerOrgMember(tenant_id=owner.tenant_id, org_id=org.id, customer_id=owner.id, role="owner", all_points=True))
    await db.execute(update(CustomerPoint).where(CustomerPoint.customer_id == owner.id, CustomerPoint.org_id.is_(None))
                     .values(org_id=org.id))
    await db.execute(update(Order).where(Order.customer_id == owner.id, Order.org_id.is_(None))
                     .values(org_id=org.id, chat_in_common=True,
                             point_id=cast(Order.delivery.op("->>")("point_id"), Integer)))
    await db.execute(update(OrderMessage).where(OrderMessage.customer_id == owner.id, OrderMessage.org_id.is_(None))
                     .values(org_id=org.id))
    if not owner.company:
        owner.company = org.name
    await db.flush()
    return org


async def sync_manager(db: AsyncSession, customer: Customer, manager_id: int | None, move_open: bool = True) -> None:
    """Менеджер владельца сменился — он же у ИП и у всех участников (и их открытых заказов)."""
    org = (await db.execute(select(CustomerOrg).where(CustomerOrg.owner_customer_id == customer.id))).scalar_one_or_none()
    if not org:
        return
    org.manager_id = manager_id
    ids = [c for c in await member_ids(db, org.id) if c != customer.id]
    if ids:
        await db.execute(update(Customer).where(Customer.id.in_(ids)).values(manager_id=manager_id))
        from app.orders.service import adopt_orphan_orders

        await adopt_orphan_orders(db, ids)
        if move_open:
            from app.orders.service import ACTIVE

            await db.execute(update(Order).where(Order.customer_id.in_(ids), Order.status.in_(list(ACTIVE)))
                             .values(manager_id=manager_id))


async def set_member_points(db: AsyncSession, ctx_org: CustomerOrg, m: CustomerOrgMember, point_ids: list[int]) -> None:
    valid = set((await db.execute(select(CustomerPoint.id).where(
        CustomerPoint.org_id == ctx_org.id, CustomerPoint.archived.is_(False), CustomerPoint.id.in_(point_ids or [0])))).scalars())
    if set(point_ids or []) - valid:
        raise HTTPException(422, "Адрес не из вашей организации")
    await db.execute(delete(CustomerOrgMemberPoint).where(CustomerOrgMemberPoint.member_id == m.id))
    for pid in sorted(valid):
        db.add(CustomerOrgMemberPoint(member_id=m.id, point_id=pid))


async def join(db: AsyncSession, org: CustomerOrg, c: Customer, point_ids: list[int], all_points: bool) -> CustomerOrgMember:
    if await org_id_of(db, c.id):
        raise HTTPException(409, "Ваш аккаунт уже состоит в организации — сначала выйдите из неё")
    n = await db.scalar(select(func.count()).where(CustomerOrgMember.org_id == org.id)) or 0
    if n >= MAX_MEMBERS:
        raise HTTPException(409, f"В организации не больше {MAX_MEMBERS} человек")
    m = CustomerOrgMember(tenant_id=org.tenant_id, org_id=org.id, customer_id=c.id, role="member", all_points=bool(all_points))
    db.add(m)
    await db.flush()
    # адреса, удалённые после приглашения, просто пропускаем
    alive = set((await db.execute(select(CustomerPoint.id).where(
        CustomerPoint.org_id == org.id, CustomerPoint.archived.is_(False), CustomerPoint.id.in_(point_ids or [0])))).scalars())
    for pid in sorted(alive):
        db.add(CustomerOrgMemberPoint(member_id=m.id, point_id=pid))
    owner = await db.get(Customer, org.owner_customer_id)
    c.manager_id = org.manager_id if org.manager_id else (owner.manager_id if owner else c.manager_id)
    from app.orders.service import adopt_orphan_orders

    await adopt_orphan_orders(db, [c.id])
    if not c.company:
        c.company = org.name
    if owner and owner.access == "approved" and c.access != "approved":
        # человека пригласил одобренный владелец ИП — цены и заказ открываются сразу
        from app.core.security import utcnow

        c.access, c.access_at = "approved", utcnow()
    return m


async def remove_member(db: AsyncSession, m: CustomerOrgMember) -> None:
    """Участник выходит (или его убирает владелец). Его заказы остаются заказами ИП (их видит владелец),
    сам он по-прежнему видит свои заказы; общий чат и чужие ветки — больше нет."""
    await db.execute(delete(CustomerOrgMemberPoint).where(CustomerOrgMemberPoint.member_id == m.id))
    await db.delete(m)


async def transfer_owner(db: AsyncSession, org: CustomerOrg, new_member: CustomerOrgMember) -> None:
    """Передать владение ИП другому участнику. Новый владелец — owner и «все адреса», прежний остаётся
    «сотрудником на всех адресах» (all_points=True). Строка ИП блокируется (SELECT ... FOR UPDATE), чтобы
    два одновременных запроса не передали владение дважды.

    Скидка ИП берётся у владельца (pricing_customer), менеджер ИП — менеджер владельца (sync_manager).
    Поэтому при смене владельца переносим discount_pct и manager_id прежнего владельца на нового, если у
    нового они не заданы, — иначе у всех участников ИП поменялась бы скидка или закрепление за менеджером.
    Личную скидку прежнего владельца не сбрасываем: у участника она больше не действует на ИП, а собственная
    скидка (не от ИП) у него могла быть и раньше — менеджер решает, оставлять ли её.
    """
    org = (await db.execute(select(CustomerOrg).where(CustomerOrg.id == org.id).with_for_update())).scalar_one()
    owner = (await db.execute(select(CustomerOrgMember).where(
        CustomerOrgMember.org_id == org.id, CustomerOrgMember.role == "owner").with_for_update())).scalar_one_or_none()
    if not owner:
        raise HTTPException(404, "Организация не найдена")
    if new_member.org_id != org.id:
        raise HTTPException(404, "Участник не найден")
    if new_member.id == owner.id:
        raise HTTPException(422, "Это уже владелец")
    old_customer = await db.get(Customer, owner.customer_id)
    new_customer = await db.get(Customer, new_member.customer_id)
    if not new_customer.manager_id and org.manager_id:
        new_customer.manager_id = org.manager_id
        from app.orders.service import adopt_orphan_orders

        await adopt_orphan_orders(db, [new_customer.id])
    if not new_customer.discount_pct and old_customer and old_customer.discount_pct:
        new_customer.discount_pct = old_customer.discount_pct
    owner.role, owner.all_points = "member", True
    new_member.role, new_member.all_points = "owner", True
    org.owner_customer_id = new_member.customer_id
    # системное сообщение в общий чат ИП (у сообщений общего чата customer_id — владелец ИП)
    from app.chats import service as chat

    chat.add(db, org.tenant_id, org.owner_customer_id, "system",
             f"Владелец ИП теперь — {new_customer.name or 'Без имени'}", org_id=org.id)


async def dissolve_org(db: AsyncSession, org: CustomerOrg, confirm_name: str) -> None:
    """Распустить ИП. Название в теле должно совпасть с названием ИП (защита от случайного нажатия).
    Заказы и переписку не удаляем — участники перестают быть участниками, а заказы, сообщения и адреса
    отвязываются от ИП (org_id = NULL) и остаются у своих авторов/владельца адреса, как у обычных клиентов.
    Внешние ключи заказов/сообщений/точек — ondelete SET NULL, поэтому удаление записи ИП их не каскадирует."""
    org = (await db.execute(select(CustomerOrg).where(CustomerOrg.id == org.id).with_for_update())).scalar_one()
    if (confirm_name or "").strip() != org.name:
        raise HTTPException(422, "Название не совпадает с названием организации")
    open_count = await db.scalar(select(func.count()).where(
        Order.org_id == org.id, Order.status.not_in(("done", "cancelled"))))
    if open_count:
        raise HTTPException(409, f"Нельзя распустить ИП: есть {open_count} незавершённых заказов — завершите или отмените их")
    await db.execute(delete(CustomerOrgMemberPoint).where(CustomerOrgMemberPoint.member_id.in_(
        select(CustomerOrgMember.id).where(CustomerOrgMember.org_id == org.id))))
    await db.execute(delete(CustomerOrgMember).where(CustomerOrgMember.org_id == org.id))
    await db.execute(delete(CustomerOrgInvite).where(CustomerOrgInvite.org_id == org.id))
    # адреса ИП отвязываются и остаются у того клиента, чей customer_id у точки (владелец ИП)
    await db.execute(update(CustomerPoint).where(CustomerPoint.org_id == org.id).values(org_id=None))
    # заказы и сообщения: org_id = NULL — история остаётся у авторов, каждый клиент видит свой диалог как раньше
    await db.execute(update(Order).where(Order.org_id == org.id).values(org_id=None, chat_in_common=False))
    await db.execute(update(OrderMessage).where(OrderMessage.org_id == org.id).values(org_id=None))
    await db.delete(org)


async def pricing_customer(db: AsyncSession, ctx: Ctx | None, customer: Customer) -> Customer:
    """Чья скидка действует в заказе: в ИП — скидка владельца (одна на организацию)."""
    if ctx and not ctx.is_owner:
        owner = await db.get(Customer, ctx.org.owner_customer_id)
        if owner:
            return owner
    return customer


async def on_merge(db: AsyncSession, keep: Customer, drop: Customer) -> None:
    """Объединение аккаунтов одного человека: членство в ИП и адреса переходят на оставшийся аккаунт.
    Иначе удаление drop каскадом удалило бы его ИП или членство."""
    await db.execute(update(CustomerPoint).where(CustomerPoint.customer_id == drop.id).values(customer_id=keep.id))
    mk = (await db.execute(select(CustomerOrgMember).where(CustomerOrgMember.customer_id == keep.id))).scalar_one_or_none()
    md = (await db.execute(select(CustomerOrgMember).where(CustomerOrgMember.customer_id == drop.id))).scalar_one_or_none()
    if not md:
        return
    if mk and mk.org_id != md.org_id:
        raise HTTPException(409, "Аккаунты состоят в разных организациях — сначала один из них должен выйти из ИП")
    if mk:  # одна и та же ИП: остаётся более сильная роль
        if md.role == "owner":
            await db.execute(delete(CustomerOrgMemberPoint).where(CustomerOrgMemberPoint.member_id == mk.id))
            await db.delete(mk)
            await db.flush()
        else:
            await db.execute(delete(CustomerOrgMemberPoint).where(CustomerOrgMemberPoint.member_id == md.id))
            await db.delete(md)
            await db.flush()
            return
    md.customer_id = keep.id
    await db.execute(update(CustomerOrg).where(CustomerOrg.owner_customer_id == drop.id).values(owner_customer_id=keep.id))
    await db.flush()


# ---------------- Вывод ----------------

def point_brief(p: CustomerPoint | None) -> dict | None:
    if not p:
        return None
    return {"id": p.id, "title": p.title or "", "address": p.address}


async def org_view(db: AsyncSession, org: CustomerOrg, *, ctx: Ctx | None = None, staff: bool = False) -> dict:
    """Карточка ИП: владельцу и менеджеру — люди и их адреса; человеку на адресе — его адреса."""
    pts = await org_points(db, org.id)
    show_people = staff or (ctx and ctx.full)
    d = {"id": org.id, "name": org.name, "inn": org.inn, "owner_id": org.owner_customer_id,
         "points": [point_brief(p) for p in pts if staff or (ctx and (ctx.full or p.id in ctx.point_ids))]}
    if ctx:
        d["me"] = {"role": ctx.member.role, "role_label": ROLES.get(ctx.member.role, ""), "all_points": ctx.member.all_points,
                   "point_ids": sorted(ctx.point_ids), "owner": ctx.is_owner, "full": ctx.full}
    if show_people:
        mems = list((await db.execute(select(CustomerOrgMember, Customer).join(Customer, Customer.id == CustomerOrgMember.customer_id)
                                      .where(CustomerOrgMember.org_id == org.id).order_by(CustomerOrgMember.id))).all())
        links: dict[int, list[int]] = {}
        for mid, pid in (await db.execute(select(CustomerOrgMemberPoint.member_id, CustomerOrgMemberPoint.point_id).where(
                CustomerOrgMemberPoint.member_id.in_([m.id for m, _ in mems] or [0])))).all():
            links.setdefault(mid, []).append(pid)
        d["members"] = [{"id": m.id, "customer_id": c.id, "name": c.name or "Без имени", "phone": c.phone,
                         "role": m.role, "role_label": ROLES.get(m.role, ""), "all_points": m.role == "owner" or m.all_points,
                         "point_ids": sorted(links.get(m.id, [])), "since": m.created_at} for m, c in mems]
    return d


async def me_brief(db: AsyncSession, customer: Customer) -> dict:
    """Для профиля клиента (/api/me): организация и роль; скидка в ИП — скидка владельца."""
    ctx = await ctx_of(db, customer.id)
    if not ctx:
        return {"org": None}
    src = await pricing_customer(db, ctx, customer)
    return {"org": {"id": ctx.org.id, "name": ctx.org.name, "role": ctx.member.role, "full": ctx.full,
                    "owner": ctx.is_owner}, "discount_pct": float(src.discount_pct or 0)}
