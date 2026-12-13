#!/usr/bin/env bash
# Обслуживание установки. ./manage.sh help — список команд.
set -euo pipefail
cd "$(dirname "$0")"
KEEP_DB=${KEEP_DB:-14}       # сколько ежедневных копий базы хранить
KEEP_FILES=${KEEP_FILES:-4}  # сколько копий фото и прайсов

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
port() { grep -E '^WEB_PORT=' .env | cut -d= -f2 | tr -d '[:space:]'; }
healthy() {
  for _ in $(seq 1 90); do
    curl -fsS --max-time 3 "http://127.0.0.1:$(port)/api/health" >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}
cli() { docker compose exec -T api python -m app.cli "$@"; }

backup() {
  mkdir -p backups && chmod 700 backups
  local ts; ts=$(date +%Y%m%d-%H%M%S)
  umask 077
  say "Бэкап базы"
  docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > "backups/db-$ts.sql.gz.part"
  mv "backups/db-$ts.sql.gz.part" "backups/db-$ts.sql.gz"
  echo "  backups/db-$ts.sql.gz ($(du -h "backups/db-$ts.sql.gz" | cut -f1))"
  # Фото и загруженные прайсы — раз в неделю (по воскресеньям) или по запросу: ./manage.sh backup --files
  if [ "${1:-}" = "--files" ] || [ "$(date +%u)" = 7 ]; then
    say "Бэкап фото и прайсов"
    docker compose exec -T api tar czf - -C /data media uploads > "backups/files-$ts.tar.gz.part"
    mv "backups/files-$ts.tar.gz.part" "backups/files-$ts.tar.gz"
    echo "  backups/files-$ts.tar.gz ($(du -h "backups/files-$ts.tar.gz" | cut -f1))"
  fi
  # .env нужен для восстановления: в нём ключ, которым зашифрованы токены ботов и пароль почты
  install -m 600 .env backups/env-latest
  ls -1t backups/db-*.sql.gz 2>/dev/null | tail -n +$((KEEP_DB + 1)) | xargs -r rm -f
  ls -1t backups/files-*.tar.gz 2>/dev/null | tail -n +$((KEEP_FILES + 1)) | xargs -r rm -f
}

case "${1:-help}" in
  status)
    docker compose ps
    curl -fsS --max-time 5 "http://127.0.0.1:$(port)/api/health" >/dev/null && echo "Сайт отвечает" || echo "Сайт не отвечает" ;;
  logs)
    shift; docker compose logs --tail "${TAIL:-100}" -f "$@" ;;
  start)
    docker compose up -d ;;
  stop)
    docker compose stop ;;
  restart)
    docker compose restart ;;
  backup)
    backup "${2:-}" ;;
  update)
    backup
    if [ -d .git ]; then
      say "Загружаю обновление"
      git pull --ff-only
    else
      echo "Папка не из git — положите новую версию файлов поверх и запустите ./manage.sh update снова"
    fi
    say "Сборка и перезапуск"
    docker compose up -d --build
    healthy || fail "После обновления сайт не отвечает. Логи: ./manage.sh logs api. Откат базы: ./manage.sh restore $(ls -1t backups/db-*.sql.gz | head -1)"
    docker image prune -f >/dev/null
    echo "Обновлено, сайт работает" ;;
  restore)
    f="${2:-}"; [ -f "$f" ] || fail "Укажите файл: ./manage.sh restore backups/db-ГГГГММДД-ЧЧММСС.sql.gz"
    if [ "${3:-}" != "--yes" ]; then
      read -rp "База будет заменена копией $f. Текущие данные пропадут. Продолжить? [да/нет] " a </dev/tty
      [ "$a" = "да" ] || exit 1
    fi
    backup
    say "Восстанавливаю $f"
    docker compose stop api worker bot
    docker compose exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" --if-exists "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
    gunzip -c "$f" | docker compose exec -T postgres sh -c 'psql -q -U "$POSTGRES_USER" "$POSTGRES_DB"' >/dev/null
    docker compose up -d
    healthy && echo "Готово" || fail "Сайт не поднялся — ./manage.sh logs api" ;;
  restore-files)
    f="${2:-}"; [ -f "$f" ] || fail "Укажите файл: ./manage.sh restore-files backups/files-….tar.gz"
    docker compose exec -T api tar xzf - -C /data < "$f" && echo "Фото и прайсы восстановлены" ;;
  setup-link)
    cli setup-key ;;
  site)
    cli site ;;
  https)
    case "${2:-}" in
      on)  cli site ${3:+"$3"} --https ;;
      off) cli site --no-https ;;
      cert)
        [ -n "${3:-}" ] && [ -f "${4:-}" ] && [ -f "${5:-}" ] || fail "./manage.sh https cert ДОМЕН ФАЙЛ.crt ФАЙЛ.key"
        docker compose cp "$4" api:/tmp/own.crt >/dev/null && docker compose cp "$5" api:/tmp/own.key >/dev/null
        rc=0; cli site "$3" --cert /tmp/own.crt --key /tmp/own.key || rc=$?
        docker compose exec -T api rm -f /tmp/own.crt /tmp/own.key
        exit $rc ;;
      *)   fail "./manage.sh https on [ДОМЕН] | off | cert ДОМЕН ФАЙЛ.crt ФАЙЛ.key" ;;
    esac ;;
  owner)
    [ -n "${2:-}" ] || fail "./manage.sh owner EMAIL — сделать владельцем аккаунт сайта с этой почтой"
    cli grant-owner "$2" ;;
  cli)
    shift; cli "$@" ;;
  *)
    cat <<'EOF'
./manage.sh status                 — что запущено, отвечает ли сайт
./manage.sh logs [api|web|bot…]    — журналы (Ctrl+C — выйти)
./manage.sh start | stop | restart
./manage.sh update                 — бэкап → новая версия → перезапуск (миграции базы — автоматически)
./manage.sh backup [--files]       — копия базы в backups/ (фото и прайсы — по воскресеньям или с --files)
./manage.sh restore ФАЙЛ           — вернуть базу из копии
./manage.sh restore-files ФАЙЛ     — вернуть фото и прайсы
./manage.sh site                   — адрес сайта и срок сертификата
./manage.sh https on [ДОМЕН] | off — HTTPS (Let's Encrypt, продлевается сам) — то же, что тумблер в админке
./manage.sh https cert ДОМЕН ФАЙЛ.crt ФАЙЛ.key — HTTPS со своим сертификатом (например wildcard компании)
./manage.sh setup-link             — новая ссылка на мастер первой настройки
./manage.sh owner EMAIL            — сделать владельцем аккаунт сайта (если потеряли доступ)
./manage.sh cli …                  — команды python -m app.cli (без аргументов — список)
EOF
    ;;
esac
