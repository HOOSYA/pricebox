"""Быстрые ответы в чате: общие шаблоны магазина (правит старший) и свои у каждого сотрудника.

В тексте можно писать {имя} — подставится имя клиента, {менеджер} — имя сотрудника."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm.attributes import flag_modified

from app.core.deps import DB, CurrentTenant, SalesStaff
from app.orders import team

router = APIRouter(prefix="/api/admin/quick-replies", tags=["chats"])
MAX = 40

DEFAULTS = [
    {"title": "Заказ собран", "text": "{имя}, ваш заказ собран и ждёт отгрузки."},
    {"title": "Уточню наличие", "text": "Сейчас уточню наличие и вернусь с ответом в течение 15 минут."},
    {"title": "Спасибо", "text": "Спасибо за заказ! Если что-то понадобится — пишите."},
]


class Reply(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=2000)


class RepliesIn(BaseModel):
    scope: str = Field(pattern="^(mine|shared)$")
    items: list[Reply] = Field(max_length=MAX)


def _out(tenant, staff) -> dict:
    shared = (tenant.settings or {}).get("quick_replies")
    return {"shared": DEFAULTS if shared is None else shared, "mine": (staff.settings or {}).get("quick_replies") or [],
            "can_edit_shared": team.is_senior(staff)}


@router.get("")
async def get_replies(tenant: CurrentTenant, staff: SalesStaff):
    return _out(tenant, staff)


@router.put("")
async def put_replies(body: RepliesIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    items = [x.model_dump() for x in body.items]
    if body.scope == "shared":
        if not team.is_senior(staff):
            raise HTTPException(403, "Общие шаблоны правит старший менеджер")
        tenant.settings = {**(tenant.settings or {}), "quick_replies": items}
        flag_modified(tenant, "settings")
    else:
        staff.settings = {**(staff.settings or {}), "quick_replies": items}
        flag_modified(staff, "settings")
    await db.commit()
    return _out(tenant, staff)
