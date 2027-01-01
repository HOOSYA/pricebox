# Прогон e2e на отдельной БД fd_orgs_test (с миграциями head) и Redis db 7, со своим API и воркером.
# /root/fd-tools/stage-test.sh "$PWD" sh tests/testdb_e2e.sh orgs orders ...
. tests/testdb_env.sh
arq app.worker.WorkerSettings >/tmp/w.log 2>&1 &
uvicorn app.main:app --port 8000 >/tmp/u.log 2>&1 &
sleep 7
rc=0
for t in "$@"; do
  echo "===== e2e_$t"
  python -c "
import asyncio,os,redis.asyncio as r
async def m():
    c=r.from_url(os.environ['REDIS_URL']); [await c.delete(k) async for k in c.scan_iter('rl:*')]; await c.aclose()
asyncio.run(m())"
  timeout 600 python -m tests.e2e_$t .price-e2e.xls > /tmp/e2e_$t.log 2>&1; r=$?
  grep -E "✗|Traceback|Error" /tmp/e2e_$t.log | head -30
  tail -2 /tmp/e2e_$t.log; [ -n "$FULL" ] && cat /tmp/e2e_$t.log
  echo "rc=$r"; [ $r -ne 0 ] && rc=1
done
[ -n "$SHOWLOG" ] && tail -60 /tmp/u.log
if [ -n "$DROPDB" ]; then  # одноразовая БД прогона: удаляем (сначала гасим свои API и воркер)
  kill %1 %2 2>/dev/null; sleep 2
  python - <<'PY'
import asyncio, os, asyncpg
async def m():
    u=os.environ['DATABASE_URL'].replace('postgresql+asyncpg','postgresql').rsplit('/',1)[0]+'/postgres'
    c=await asyncpg.connect(u); await c.execute(f'DROP DATABASE IF EXISTS "{os.environ["TESTDB"]}" WITH (FORCE)'); await c.close()
asyncio.run(m())
PY
fi
exit $rc
