"""Настройки → «Резервные копии» (владелец и разработчик).

Копии делает и восстанавливает отдельный сервис backup (deploy/backup.sh) — у приложения нет доступа к самим
файлам копий. Сюда видна только папка заданий /backup-ctl: состояние сервиса (status.json) и задание (request.json).
"""
import asyncio
import json
import logging
import os
import re
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, OwnerStaff, rate_limit
from app.core.security import verify_password

log = logging.getLogger("backups")
CTL = os.environ.get("BACKUP_CTL", "/backup-ctl")
router = APIRouter(prefix="/api/admin/backups", tags=["backups"])
CONFIRM = "ВОССТАНОВИТЬ"
NAME = re.compile(r"^[A-Za-z0-9._-]+\.sql\.gz$")


def _status() -> dict | None:
    try:
        with open(os.path.join(CTL, "status.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _kind(name: str) -> str:
    for k in ("auto", "manual", "safety"):
        if name.endswith(f"-{k}.sql.gz"):
            return k
    return "other"


def _request(body: dict) -> str:
    """Положить задание сервису копий. Атомарно и без перезаписи: два одновременных запроса
    (двойное нажатие, две вкладки) не затрут друг друга — второй получит 409."""
    path = os.path.join(CTL, "request.json")
    if os.path.exists(path):
        raise HTTPException(409, "Предыдущее задание ещё не взято в работу — подождите несколько секунд")
    rid = secrets.token_hex(6)
    tmp = f"{path}.{rid}.tmp"  # у каждого запроса свой временный файл
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({**body, "id": rid}, f, ensure_ascii=False)
        try:
            os.link(tmp, path)  # создаёт request.json, только если его ещё нет
        except FileExistsError:
            raise HTTPException(409, "Предыдущее задание ещё не взято в работу — подождите несколько секунд") from None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return rid


@router.get("")
async def state(staff: OwnerStaff):
    st = _status()
    if not st:
        return {"available": False}
    alive = False
    try:
        alive = time.time() - os.path.getmtime(os.path.join(CTL, "status.json")) < 150
    except OSError:
        pass
    pending = os.path.exists(os.path.join(CTL, "request.json"))
    return {
        "available": True, "alive": alive, "busy": st.get("busy") or ("queued" if pending else None),
        "schedule": st.get("schedule"), "keep": st.get("keep"), "env_saved": st.get("env_saved"),
        "migrate_pending": st.get("migrate_pending"), "last": st.get("last"),
        "items": [{**i, "kind": _kind(i["name"])} for i in st.get("items") or []],
        "files": st.get("files") or [],
    }


class RunIn(BaseModel):
    files: bool = False


@router.post("/run", dependencies=[rate_limit("backup-run", 6, 600)])
async def run(body: RunIn, request: Request, db: DB, tenant: CurrentTenant, staff: OwnerStaff):
    st = _status()
    if not st:
        raise HTTPException(503, "Сервис резервных копий не запущен")
    if st.get("busy"):
        raise HTTPException(409, "Сервис занят — дождитесь окончания")
    rid = _request({"action": "backup", "files": body.files})
    await audit(db, tenant.id, staff.id, "backup.run", "tenant", tenant.id, {"files": body.files}, request)
    await db.commit()
    return {"id": rid}


class RestoreIn(BaseModel):
    name: str = Field(max_length=120)
    files: bool = False
    password: str = Field(min_length=1, max_length=200)
    confirm: str = Field(max_length=40)


@router.post("/restore", dependencies=[rate_limit("backup-restore", 5, 900)])
async def restore(body: RestoreIn, request: Request, db: DB, tenant: CurrentTenant, staff: OwnerStaff):
    """Вернуть базу к состоянию копии. Подтверждение: пароль сотрудника и слово ВОССТАНОВИТЬ.
    Перед восстановлением сервис сам делает страховочную копию текущей базы."""
    if body.confirm.strip().upper() != CONFIRM:
        raise HTTPException(422, f"Для подтверждения впишите слово {CONFIRM}")
    if not staff.password_hash or not verify_password(staff.password_hash, body.password):
        raise HTTPException(403, "Неверный пароль")
    st = _status()
    if not st:
        raise HTTPException(503, "Сервис резервных копий не запущен")
    if st.get("busy"):
        raise HTTPException(409, "Сервис занят — дождитесь окончания")
    if not NAME.match(body.name) or body.name not in {i["name"] for i in st.get("items") or []}:
        raise HTTPException(404, "Копия не найдена")
    # Запись журнала делаем до восстановления; после него журнал вернётся к состоянию копии, поэтому сервис
    # дублирует событие в своём history.log рядом с копиями.
    await audit(db, tenant.id, staff.id, "backup.restore", "tenant", tenant.id, {"name": body.name, "files": body.files}, request)
    await db.commit()
    rid = _request({"action": "restore", "name": body.name, "files": body.files, "by": staff.email})
    log.warning("восстановление из %s запрошено сотрудником %s", body.name, staff.id)
    return {"id": rid}


async def migrate_after_restore() -> str | None:
    """После восстановления старой копии схема базы может отставать от кода — догоняем миграциями.
    Вызывается воркером раз в минуту; флаг ставит сервис копий."""
    flag = os.path.join(CTL, "migrate")
    if not os.path.exists(flag):
        return None
    proc = await asyncio.create_subprocess_exec("alembic", "upgrade", "head", cwd="/srv",
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        log.error("миграции после восстановления не прошли: %s", out.decode(errors="replace")[-500:])
        return "error"
    try:
        os.remove(flag)
    except OSError:
        pass
    log.info("после восстановления база доведена до текущей версии")
    return "ok"
