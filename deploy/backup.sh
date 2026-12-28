#!/bin/sh
# Резервные копии: отдельный контейнер (postgres:16-alpine — pg_dump той же версии, что и база).
#
# Что копируется:
#   db-…sql.gz    — вся база: товары, прайсы, заказы, клиенты, переписка, сотрудники, настройки (ежедневно)
#   files-…tar.gz — загруженные фото товаров и файлы прайсов (раз в неделю, по воскресеньям, и перед восстановлением)
#   env-latest    — .env: пароль базы и ключ, которым зашифрованы токены ботов и пароль почты
# Не копируется: код (берётся из поставки), фото-библиотека видов assets/ (часть поставки), сертификаты HTTPS
# (выпускаются заново).
#
# Админка не трогает копии сама: она кладёт задание в ctl/request.json и читает ctl/status.json.
# Восстановление: страховочная копия → база из копии разворачивается рядом (flower_restore) → быстрая подмена
# имени базы. Текущая база не удаляется сразу, а остаётся как flower_prev до следующего восстановления.
set -u
B=/backups
C=$B/ctl
DB=${POSTGRES_DB:-flower}
AT=${BACKUP_AT:-03:30}
KEEP_AUTO=${KEEP_DB:-14}
KEEP_MANUAL=10
KEEP_SAFETY=5
KEEP_FILES=${KEEP_FILES:-4}
export PGHOST=${PGHOST:-postgres} PGUSER=${POSTGRES_USER:-flower} PGPASSWORD=${POSTGRES_PASSWORD:-flower}
umask 077
mkdir -p "$C"
chown 1000:1000 "$C" 2>/dev/null; chmod 755 "$C"

BUSY=""
LAST_ACTION="" LAST_OK="" LAST_MSG="" LAST_AT="" LAST_ID=""
le() { [ "$(printf '%s\n%s\n' "$1" "$2" | sort | head -1)" = "$1" ]; }  # строка $1 <= $2
clean() { tr '"\n\\' "'  "; }
log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$B/history.log"; }
now() { date '+%Y-%m-%dT%H:%M:%S%z'; }

status() {
  t="$C/.status.tmp"
  {
    printf '{"updated":"%s","busy":%s,"schedule":"%s","keep":{"auto":%s,"files":%s},' "$(now)" \
      "$([ -n "$BUSY" ] && printf '"%s"' "$BUSY" || printf null)" "$AT" "$KEEP_AUTO" "$KEEP_FILES"
    printf '"env_saved":%s,"migrate_pending":%s,' "$([ -f "$B/env-latest" ] && echo true || echo false)" \
      "$([ -f "$C/migrate" ] && echo true || echo false)"
    if [ -n "$LAST_ACTION" ]; then
      printf '"last":{"action":"%s","ok":%s,"message":"%s","at":"%s","id":"%s"},' "$LAST_ACTION" "$LAST_OK" "$LAST_MSG" "$LAST_AT" "$LAST_ID"
    else
      printf '"last":null,'
    fi
    printf '"items":['
    first=1
    for f in $(ls -1t "$B"/db-*.sql.gz "$B"/pre-*.sql.gz 2>/dev/null); do
      [ -f "$f" ] || continue
      [ $first = 1 ] || printf ','
      first=0
      printf '{"name":"%s","size":%s,"mtime":%s}' "$(basename "$f")" "$(stat -c %s "$f")" "$(stat -c %Y "$f")"
    done
    printf '],"files":['
    first=1
    for f in $(ls -1t "$B"/files-*.tar.gz 2>/dev/null); do
      [ $first = 1 ] || printf ','
      first=0
      printf '{"name":"%s","size":%s,"mtime":%s}' "$(basename "$f")" "$(stat -c %s "$f")" "$(stat -c %Y "$f")"
    done
    printf ']}'
  } > "$t" && chmod 644 "$t" && mv "$t" "$C/status.json"
}

done_with() { # действие ok(true|false) сообщение id
  LAST_ACTION=$1 LAST_OK=$2 LAST_MSG=$3 LAST_AT=$(now) LAST_ID=${4:-}
  BUSY=""
  log "$1: $3"
  status
}

dump_db() { # вид (auto|manual|safety) → печатает имя файла
  ts=$(date +%Y%m%d-%H%M%S)
  f="$B/db-$ts-$1.sql.gz"
  if pg_dump -d "$DB" 2>"$B/.err" | gzip > "$f.part" && gunzip -c "$f.part" | tail -n 5 | grep -q "dump complete"; then
    mv "$f.part" "$f"
    echo "$f"
  else
    rm -f "$f.part"
    return 1
  fi
}

dump_files() { # вид
  ts=$(date +%Y%m%d-%H%M%S)
  f="$B/files-$ts-$1.tar.gz"
  tar czf "$f.part" -C /data media uploads 2>"$B/.err" && mv "$f.part" "$f" && echo "$f"
}

save_env() { [ -f /env/.env ] && cp /env/.env "$B/env-latest" && chmod 600 "$B/env-latest"; }

prune() {
  ls -1t "$B"/db-*-auto.sql.gz 2>/dev/null | tail -n +$((KEEP_AUTO + 1)) | xargs -r rm -f
  ls -1t "$B"/db-*-manual.sql.gz 2>/dev/null | tail -n +$((KEEP_MANUAL + 1)) | xargs -r rm -f
  ls -1t "$B"/db-*-safety.sql.gz 2>/dev/null | tail -n +$((KEEP_SAFETY + 1)) | xargs -r rm -f
  ls -1t "$B"/files-*.tar.gz 2>/dev/null | tail -n +$((KEEP_FILES + 1)) | xargs -r rm -f
}

backup() { # вид id с_файлами
  BUSY=backup; status
  if f=$(dump_db "$1"); then
    msg="Копия базы $(basename "$f") ($(du -h "$f" | cut -f1))"
    if [ "$3" = 1 ]; then
      if g=$(dump_files "$1"); then msg="$msg, фото и прайсы — $(du -h "$g" | cut -f1)"; else msg="$msg; фото скопировать не удалось"; fi
    fi
    save_env
    prune
    done_with backup true "$msg" "$2"
  else
    done_with backup false "Не удалось сделать копию базы: $(head -c 200 "$B/.err" | clean)" "$2"
  fi
}

psql_q() { psql -X -q -v ON_ERROR_STOP=1 "$@"; }

restore() { # имя_копии с_файлами id
  name=$1 files=$2 id=$3
  BUSY=restore; status
  case "$name" in
    *[!A-Za-z0-9._-]*|"") done_with restore false "Неверное имя копии" "$id"; return ;;
  esac
  src="$B/$name"
  [ -f "$src" ] || { done_with restore false "Копия $name не найдена" "$id"; return; }
  log "восстановление из $name (фото: $files)"
  if ! safe=$(dump_db safety); then
    done_with restore false "Не удалось сделать страховочную копию — восстановление отменено, ничего не изменено" "$id"; return
  fi
  [ "$files" = 1 ] && dump_files safety >/dev/null
  tmp="${DB}_restore"
  psql_q -d postgres -c "DROP DATABASE IF EXISTS \"$tmp\";" -c "CREATE DATABASE \"$tmp\" OWNER \"$PGUSER\";" 2>"$B/.err" || {
    done_with restore false "Не удалось подготовить базу для восстановления: $(head -c 200 "$B/.err" | clean)" "$id"; return; }
  if ! gunzip -c "$src" | psql_q -d "$tmp" >/dev/null 2>"$B/.err"; then
    psql_q -d postgres -c "DROP DATABASE IF EXISTS \"$tmp\";" 2>/dev/null
    done_with restore false "Копия не развернулась, рабочая база не тронута: $(head -c 200 "$B/.err" | clean)" "$id"; return
  fi
  psql_q -d postgres -c "DROP DATABASE IF EXISTS \"${DB}_prev\";" 2>/dev/null
  ok=0
  for i in $(seq 1 30); do  # приложение переподключается — подменяем имя, пока к базе никто не подключён
    if psql_q -d postgres \
        -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$DB' AND pid<>pg_backend_pid();" \
        -c "ALTER DATABASE \"$DB\" RENAME TO \"${DB}_prev\";" >/dev/null 2>"$B/.err"; then
      if psql_q -d postgres -c "ALTER DATABASE \"$tmp\" RENAME TO \"$DB\";" >/dev/null 2>>"$B/.err"; then
        ok=1; break
      fi
      psql_q -d postgres -c "ALTER DATABASE \"${DB}_prev\" RENAME TO \"$DB\";" >/dev/null 2>&1
    fi
    sleep 1
  done
  if [ $ok != 1 ]; then
    psql_q -d postgres -c "DROP DATABASE IF EXISTS \"$tmp\";" 2>/dev/null
    done_with restore false "База занята, подмена не удалась — рабочая база не тронута. Попробуйте ещё раз" "$id"; return
  fi
  echo "$name" > "$C/migrate" && chmod 666 "$C/migrate"  # воркер доведёт схему базы до текущей версии кода
  msg="База восстановлена из $name. Страховочная копия: $(basename "$safe")"
  if [ "$files" = 1 ]; then
    ts=$(echo "$name" | sed -n 's/^db-\([0-9]\{8\}-[0-9]\{6\}\).*/\1/p')
    arch=""
    for f in $(ls -1t "$B"/files-*.tar.gz 2>/dev/null); do  # ближайшая копия фото не новее копии базы
      fts=$(basename "$f" | sed -n 's/^files-\([0-9]\{8\}-[0-9]\{6\}\).*/\1/p')
      if [ -z "$ts" ] || le "$fts" "$ts"; then arch=$f; break; fi
    done
    if [ -n "$arch" ] && tar xzf "$arch" -C /data 2>/dev/null; then
      msg="$msg; фото и прайсы возвращены из $(basename "$arch")"
    else
      msg="$msg; подходящей копии фото нет — фото не менялись"
    fi
  fi
  done_with restore true "$msg" "$id"
}

# ---------- главный цикл ----------
# недописанные копии (сервис остановили посреди дампа) — не нужны и занимают место
rm -f "$B"/*.part
last_auto_day=$(ls -1t "$B"/db-*-auto.sql.gz 2>/dev/null | head -1 | sed -n 's/.*db-\([0-9]\{8\}\)-.*/\1/p')
log "сервис копий запущен, ежедневная копия в $AT"
status
n=0
while true; do
  if [ -f "$C/request.json" ]; then
    req=$(cat "$C/request.json"); rm -f "$C/request.json"
    action=$(echo "$req" | sed -n 's/.*"action": *"\([a-z]*\)".*/\1/p')
    id=$(echo "$req" | sed -n 's/.*"id": *"\([A-Za-z0-9-]*\)".*/\1/p')
    name=$(echo "$req" | sed -n 's/.*"name": *"\([A-Za-z0-9._-]*\)".*/\1/p')
    files=$(echo "$req" | grep -q '"files": *true' && echo 1 || echo 0)
    case "$action" in
      backup) backup manual "$id" "$files" ;;
      restore) restore "$name" "$files" "$id" ;;
      *) done_with "${action:-?}" false "Неизвестное задание" "$id" ;;
    esac
  fi
  today=$(date +%Y%m%d)
  if le "$AT" "$(date +%H:%M)"; then
    if [ "$last_auto_day" != "$today" ]; then
      # фото и прайсы — по воскресеньям, а если их копии ещё нет — сразу
      wf=0; { [ "$(date +%u)" = 7 ] || ! ls "$B"/files-*.tar.gz >/dev/null 2>&1; } && wf=1
      backup auto "auto-$today" "$wf"
      last_auto_day=$today
    fi
  fi
  n=$((n + 1))
  [ $((n % 12)) = 0 ] && status  # раз в минуту — признак, что сервис жив
  sleep 5
done
