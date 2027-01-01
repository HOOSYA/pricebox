# source из backend/: DATABASE_URL -> база fd_orgs_test (создаётся), REDIS_URL -> db 7, alembic upgrade head, тенант main
# source-able: switch DATABASE_URL to test DB and ensure it exists. TESTDB / TESTREDIS — своя БД и db Redis
# (параллельные прогоны с разными миграциями не мешают друг другу)
export TESTDB=${TESTDB:-fd_orgs_test}
export DATABASE_URL=$(python -c "import os;u=os.environ['DATABASE_URL'];print(u.rsplit('/',1)[0]+'/'+os.environ['TESTDB'])")
python - <<'PY'
import asyncio, os, asyncpg
async def m():
    u=os.environ['DATABASE_URL'].replace('postgresql+asyncpg','postgresql').rsplit('/',1)[0]+'/postgres'
    c=await asyncpg.connect(u)
    n=os.environ['TESTDB']
    assert n.startswith('fd_') and n.endswith('_test') and n.replace('_','').isalnum(), n
    if not await c.fetchval("select 1 from pg_database where datname=$1", n):
        await c.execute(f'CREATE DATABASE "{n}"')
    await c.close()
asyncio.run(m())
PY
export REDIS_URL=$(python -c "import os;u=os.environ.get('REDIS_URL','redis://redis:6379/0');print(u.rsplit('/',1)[0]+'/'+os.environ.get('TESTREDIS','7'))")
alembic upgrade head >/tmp/alembic.log 2>&1 || { tail -20 /tmp/alembic.log; exit 1; }
python - <<'PY'
import asyncio
from sqlalchemy import select
from app.core.db import SessionLocal
from app.core.config import settings
from app.models import Tenant
async def m():
    async with SessionLocal() as db:
        if not (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one_or_none():
            db.add(Tenant(slug=settings.default_tenant, name="Main test", title="t", manager_name="")); await db.commit()
asyncio.run(m())
PY
python -c "
import asyncio,os,redis.asyncio as r
async def m():
    c=r.from_url(os.environ['REDIS_URL']); await c.flushdb(); await c.aclose()
asyncio.run(m())"
