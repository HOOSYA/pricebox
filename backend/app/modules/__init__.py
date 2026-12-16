"""Модули: дополнительные возможности, которые включаются для конкретной компании.

Хранится в tenants.settings["modules"] = {ключ: bool}; без записи — значение по умолчанию.

Ядро не знает, чем торгует компания. Всё отраслевое (слова «стебель» и «банч», разбор цветочных
названий, справочник видов, стартовые категории, тексты бота) отдаёт модуль через точки встраивания:
пакет app/modules/<ключ>/hooks.py со словарём HOOKS. Ядро спрашивает реестр — hooks()/first()/vocab() —
и получает реализации только включённых модулей. Новому модулю не нужно ничего прописывать в ядре.

Точки встраивания (все необязательные):
  vocab: dict                — слова интерфейса и бота поверх VOCAB ядра
  bot_texts: dict[str, str]  — тексты бота по умолчанию поверх текстов ядра (правки компании — сильнее)
  parse: object              — разбор строки прайса: expand, length_from_name, classify, color,
                               group_noise, unit_without_pack, title_with_length, category_path
  on_enable(db, tenant)      — async: подготовить данные при включении (например, стартовые категории)
  preset: dict               — вариант «чем торгуете» в мастере первой настройки
"""
from importlib import import_module
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm.attributes import flag_modified

from app.core import license
from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, require_perm
from app.models import StaffUser, Tenant

# ключ: (название, что даёт, включён по умолчанию)
MODULES: dict[str, tuple[str, str, bool]] = {
    "flowers": ("Цветы", "Справочник видов и фото-база, цена за стебель, банчи, длина стебля, категории цветочного опта", False),
    "supply": ("Закупка", "Сводка позиций по активным заказам для закупщика", True),
    "mailing": ("Рассылка прайса", "Списки адресов у менеджеров и рассылка актуального прайса по почте", True),
    "preorder": ("Предзаказ", "Заказ по полному каталогу в заданные дни недели и сводка для закупки", False),
    "feedback": ("Претензии и оценки", "Претензии с фото после получения заказа, оценка заказа и рейтинг менеджеров", True),
}
# Платные модули: ставятся вместе с системой, но включаются только с ключом (app.core.license)
PAID: set[str] = set()
# Права, которые имеют смысл только с модулем
PERM_MODULE = {"supply": "supply", "mailing": "mailing", "preorder": "preorder"}

# Слова ядра: обычный опт — штуки и упаковки. Модуль может заменить любое слово (точка vocab).
VOCAB: dict[str, Any] = {
    "unit": ["шт.", "шт.", "шт."],         # «10 шт. в упаковке»: формы для 1 / 2 / 5
    "per_unit": "шт.",                     # «120 ₽ / шт.»
    "unit_short": "шт.",
    "price_per_unit": "Цена за шт.",
    "icon": "box",                         # значок товара без фото
    "units": {"piece": "штука", "pack": "упаковка"},  # единицы продажи — выбор в карточке товара
    # упаковка: как назвать, «в чём», «за что», коротко; ключ — price_unit товара
    "packs": {"pack": {"name": "упаковка", "in": "упаковке", "for": "упаковку", "short": "упак.",
                       "forms": ["упаковка", "упаковки", "упаковок"]}},
    "length": None,                        # подпись длины товара; None — длину не показываем
    "kind": "Тип товара", "kind_hint": "",
    "variety": "Модель / артикул", "variety_short": "Модель", "variety_hint": "",
    "country_hint": "",
    "pack_qty": "Штук в упаковке", "pack_qty_short": "В упаковке",
    "empty_cart": "Добавьте товары из каталога",
    "claim_hint": "Брак, недовложение, пересорт — сообщите с фото",
}


def enabled(tenant: Tenant | None, key: str) -> bool:
    stored = ((tenant.settings or {}).get("modules") or {}) if tenant else {}
    if not stored.get(key, MODULES[key][2]):
        return False
    return key not in PAID or license.allows(tenant, key)  # платный — только с действующим ключом


def active(tenant: Tenant | None) -> list[str]:
    return [k for k in MODULES if enabled(tenant, k)]


# ---------- точки встраивания ----------

_HOOKS: dict[str, dict] = {}


def _hooks_of(key: str) -> dict:
    if key not in _HOOKS:
        try:
            _HOOKS[key] = getattr(import_module(f"app.modules.{key}.hooks"), "HOOKS", {})
        except ModuleNotFoundError as e:
            if e.name != f"app.modules.{key}.hooks" and e.name != f"app.modules.{key}":
                raise
            _HOOKS[key] = {}
    return _HOOKS[key]


def hooks(tenant: Tenant | None, name: str, keys: list[str] | None = None) -> list:
    """Реализации точки name у включённых модулей (или у явно перечисленных keys) — в порядке MODULES."""
    return [h[name] for k in (keys if keys is not None else active(tenant)) if name in (h := _hooks_of(k))]


def first(tenant: Tenant | None, name: str, default=None, keys: list[str] | None = None):
    found = hooks(tenant, name, keys)
    return found[0] if found else default


def vocab(tenant: Tenant | None, keys: list[str] | None = None) -> dict:
    """Слова ядра, поверх — слова включённых модулей (вложенные словари дополняются, а не заменяются)."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in VOCAB.items()}
    for extra in hooks(tenant, "vocab", keys):
        for k, v in extra.items():
            out[k] = {**out[k], **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def pack_word(v: dict, price_unit: str | None, field: str = "name"):
    """Название упаковки из словаря: банч, упаковка… Неизвестная единица — как обычная упаковка."""
    packs = v["packs"]
    return (packs.get(price_unit or "") or packs["pack"])[field]


def presets() -> list[dict]:
    """Варианты «чем торгуете» для мастера первой настройки: модуль + его описание."""
    return [{"module": k, **p} for k in MODULES if (p := _hooks_of(k).get("preset"))]


def require_module(key: str):
    async def dep(tenant: CurrentTenant) -> None:
        if not enabled(tenant, key):
            raise HTTPException(404, f"Модуль «{MODULES[key][0]}» выключен")
    return Depends(dep)


async def turn_on(db, tenant: Tenant, key: str) -> None:
    """Включить модуль и дать ему подготовить данные (стартовые категории и т. п.)."""
    s = dict(tenant.settings or {})
    s["modules"] = {**(s.get("modules") or {}), key: True}
    tenant.settings = s
    flag_modified(tenant, "settings")
    if fn := _hooks_of(key).get("on_enable"):
        await fn(db, tenant)


router = APIRouter(prefix="/api/admin/modules", tags=["modules"])
Staff = Annotated[StaffUser, Depends(require_perm("company"))]


def _out(tenant: Tenant) -> dict:
    lic = license.valid(tenant)
    exp = {m: d["exp"] for d in lic for m in d["modules"]}
    return {"items": [{"key": k, "title": t, "text": d, "on": enabled(tenant, k), "paid": k in PAID,
                       "licensed": k not in PAID or k in exp, "until": exp.get(k)} for k, (t, d, _) in MODULES.items()],
            "install_id": license.install_id(tenant), "licenses": lic}


@router.get("")
async def list_modules(db: DB, tenant: CurrentTenant, staff: Staff):
    if not license.install_id(tenant):
        license.ensure_install_id(tenant)
        await db.commit()
    return _out(tenant)


class LicenseIn(BaseModel):
    key: str


@router.post("/license")
async def add_license(body: LicenseIn, db: DB, tenant: CurrentTenant, staff: Staff):
    """Ввести ключ платного модуля: проверяется подпись, срок и привязка к этой установке."""
    key = "".join(body.key.split())[:4000]
    try:
        data = license.check(key, license.ensure_install_id(tenant))
    except license.LicenseError as e:
        raise HTTPException(422, str(e)) from None
    keys = [k for k in ((tenant.settings or {}).get("licenses") or [])
            if _lic_id(k) != data.get("id")]  # тот же ключ повторно (или продлённый) — заменяет прежний
    tenant.settings = {**(tenant.settings or {}), "licenses": keys + [key]}
    flag_modified(tenant, "settings")
    await audit(db, tenant.id, staff.id, "license.add", "tenant", tenant.id,
                {"id": data.get("id"), "modules": data["modules"], "exp": data.get("exp")})
    await db.commit()
    return _out(tenant)


def _lic_id(key: str) -> str | None:
    try:
        return license.decode(key).get("id")
    except license.LicenseError:
        return None


@router.delete("/license/{lic_id}")
async def remove_license(lic_id: str, db: DB, tenant: CurrentTenant, staff: Staff):
    keys = (tenant.settings or {}).get("licenses") or []
    left = [k for k in keys if _lic_id(k) != lic_id]
    if len(left) == len(keys):
        raise HTTPException(404, "Такого ключа нет")
    tenant.settings = {**(tenant.settings or {}), "licenses": left}
    flag_modified(tenant, "settings")
    await audit(db, tenant.id, staff.id, "license.remove", "tenant", tenant.id, {"id": lic_id})
    await db.commit()
    return _out(tenant)


class ModuleIn(BaseModel):
    on: bool


@router.put("/{key}")
async def set_module(key: str, body: ModuleIn, db: DB, tenant: CurrentTenant, staff: Staff):
    if key not in MODULES:
        raise HTTPException(404, "Нет такого модуля")
    if body.on and key in PAID and not license.allows(tenant, key):
        raise HTTPException(403, f"Модуль «{MODULES[key][0]}» включается по ключу — введите его выше")
    if body.on:
        await turn_on(db, tenant, key)
    else:
        s = dict(tenant.settings or {})
        s["modules"] = {**(s.get("modules") or {}), key: False}
        tenant.settings = s
        flag_modified(tenant, "settings")
    await audit(db, tenant.id, staff.id, "module.on" if body.on else "module.off", "tenant", tenant.id, {"module": key})
    await db.commit()
    return _out(tenant)
