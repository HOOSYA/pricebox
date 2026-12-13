#!/usr/bin/env bash
# Установка на чистый сервер (Ubuntu 22.04/24.04, Debian 12). Запуск из папки проекта:
#
#   sudo ./install.sh
#
# Без вопросов (для автоматизации):
#   sudo DOMAIN=price.example.ru HTTPS=1 ./install.sh  — домен и сразу сертификат Let's Encrypt
#   sudo DOMAIN=price.example.ru HTTPS=0 ./install.sh  — домен, пока по HTTP (HTTPS — потом тумблером в админке)
#   sudo DOMAIN= ./install.sh                           — без домена, по IP
#   NO_PROXY=1 — без встроенного веб-сервера: сайт на 127.0.0.1:WEB_PORT (8088) для вашего nginx/Traefik
#   NO_CRON=1  — не ставить ежедневный бэкап в cron
#
# Что делает: ставит Docker (если нет), создаёт .env со случайными паролями и ключами, собирает и запускает
# сервисы, создаёт компанию и печатает ссылку на мастер настройки в браузере.
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
rand() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "${1:-32}"; }

[ "$(id -u)" = 0 ] || fail "Запустите от root: sudo ./install.sh"
[ -f docker-compose.yml ] && [ -f .env.example ] || fail "Запускайте из папки проекта (рядом docker-compose.yml)"
if [ -f .env ]; then
  fail "Уже установлено (.env есть). Обновление — ./manage.sh update, новая ссылка на мастер — ./manage.sh setup-link"
fi

# ---------- Docker ----------
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  say "Ставлю Docker"
  command -v curl >/dev/null || { apt-get update -qq && apt-get install -y -qq curl ca-certificates; }
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi
docker compose version >/dev/null 2>&1 || fail "Не удалось установить Docker Compose"

# ---------- Адрес сайта ----------
IP=$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')
if [ -z "${DOMAIN+x}" ]; then
  say "Адрес сайта"
  echo "Домен, на котором будет сайт (например price.mycompany.ru). A-запись домена должна указывать на ${IP:-IP этого сервера}."
  echo "Можно оставить пустым — сайт откроется по IP, домен задаётся потом в админке."
  read -rp "Домен: " DOMAIN </dev/tty || DOMAIN=""
fi
DOMAIN=$(echo "${DOMAIN:-}" | tr 'A-Z' 'a-z' | sed -E 's#^https?://##; s#/.*$##')

if [ -n "$DOMAIN" ]; then
  RESOLVED=$(getent hosts "$DOMAIN" | awk '{print $1}' | head -1 || true)
  if [ -z "$RESOLVED" ]; then
    echo "⚠ $DOMAIN пока не находится в DNS."
  elif [ -n "$IP" ] && [ "$RESOLVED" != "$IP" ]; then
    echo "⚠ $DOMAIN указывает на $RESOLVED, а у сервера $IP — проверьте A-запись."
  fi
  if [ -z "${HTTPS+x}" ] && [ -z "${NO_PROXY:-}" ]; then
    echo "HTTPS-сертификат (Let's Encrypt, бесплатно, продлевается сам) можно выпустить сейчас или потом тумблером"
    echo "в админке: Настройки → Адрес сайта."
    read -rp "Выпустить сертификат сейчас? [y/N] " a </dev/tty || a=""
    case "$a" in [yYдД]*) HTTPS=1 ;; *) HTTPS=0 ;; esac
  fi
  PUBLIC_URL="http://$DOMAIN"; MAILDOM="$DOMAIN"
else
  HTTPS=0; MAILDOM="example.com"
fi
if [ -n "${NO_PROXY:-}" ]; then
  HTTPS=0; PROFILES=""; BIND="127.0.0.1"; PORT="${WEB_PORT:-8088}"
  [ -n "$DOMAIN" ] || PUBLIC_URL="http://${IP:-localhost}:$PORT"
else
  PROFILES="proxy"; BIND="127.0.0.1"; PORT="${WEB_PORT:-8088}"
  [ -n "$DOMAIN" ] || PUBLIC_URL="http://${IP:-localhost}"
fi

# ---------- .env ----------
say "Настройки (.env)"
setv() {  # setv KEY VALUE — заменить или добавить строку KEY=VALUE
  local k="$1" v="$2"
  if grep -qE "^${k}=" .env; then
    K="$k" V="$v" awk 'BEGIN{k=ENVIRON["K"]; v=ENVIRON["V"]} index($0, k"=")==1 {print k"="v; next} {print}' .env > .env.tmp && mv .env.tmp .env
  else
    printf '%s=%s\n' "$k" "$v" >> .env
  fi
}
umask 077
cp .env.example .env
setv ENV prod
setv PUBLIC_URL "$PUBLIC_URL"
setv WEB_PORT "$PORT"
setv WEB_BIND "$BIND"
setv COMPOSE_PROFILES "$PROFILES"
setv POSTGRES_PASSWORD "$(rand 32)"
setv SECRETS_KEY "$(rand 44)"
setv TELEGRAM_WEBHOOK_SECRET "$(rand 32)"
setv DEFAULT_TENANT main
setv MAIL_DOMAIN "$MAILDOM"
setv SMTP_FROM "Прайс <noreply@$MAILDOM>"
chmod 600 .env
echo "  $DIR/.env — пароли и ключи сгенерированы (файл доступен только root)"

# ---------- Запуск ----------
say "Сборка и запуск (несколько минут)"
docker compose up -d --build

say "Жду готовности"
for _ in $(seq 1 90); do
  if curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
[ "${ok:-}" = 1 ] || fail "Сайт не отвечает. Логи: docker compose logs api web --tail 50"

docker compose exec -T api python -m app.cli init-tenant >/dev/null

# ---------- Домен и HTTPS ----------
if [ -n "$DOMAIN" ] && [ -z "${NO_PROXY:-}" ]; then
  if [ "${HTTPS:-0}" = 1 ]; then
    say "Выпускаю сертификат для $DOMAIN"
    docker compose exec -T api python -m app.cli site "$DOMAIN" --https \
      || echo "  Сайт работает по HTTP. Включить HTTPS потом: Настройки → Адрес сайта или ./manage.sh https on $DOMAIN"
  else
    docker compose exec -T api python -m app.cli site "$DOMAIN" --no-https >/dev/null 2>&1 \
      || echo "⚠ $DOMAIN пока не открывает этот сервер — сайт доступен по IP, домен задаётся в Настройки → Адрес сайта"
  fi
fi
LINK=$(docker compose exec -T api python -m app.cli setup-key | tail -1)

# ---------- Бэкап каждый день ----------
if [ -z "${NO_CRON:-}" ] && [ -d /etc/cron.d ]; then
  echo "30 3 * * * root cd $DIR && ./manage.sh backup >> $DIR/backups/backup.log 2>&1" > /etc/cron.d/price-backup
  mkdir -p backups && chmod 700 backups
  echo "  Ежедневный бэкап в 03:30 → $DIR/backups"
fi

say "Готово"
echo "Откройте ссылку и пройдите настройку (название, направление, владелец):"
echo
echo "  $LINK"
echo
[ -n "${NO_PROXY:-}" ] && echo "Проксируйте домен на http://127.0.0.1:$PORT (см. docs/INSTALL.md)."
[ -z "${NO_PROXY:-}" ] && [ "${HTTPS:-0}" != 1 ] && echo "HTTPS включается тумблером: Настройки → Адрес сайта (или ./manage.sh https on ДОМЕН)."
echo "Ссылка действует 7 дней. Новая: ./manage.sh setup-link. Все команды: ./manage.sh help"
