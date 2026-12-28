# Прайсбокс — архитектура

Архитектура, схема БД и порядок разработки.

## 1. Стек

| Слой | Выбор | Почему |
|---|---|---|
| Frontend | Vue 3 + TypeScript + Vite + Tailwind CSS + Pinia + vue-router, PWA | Лёгкий бандл, быстрый мобильный каталог; админка — отдельный lazy-чанк того же приложения |
| Mini App | Telegram Web Apps SDK (`telegram-web-app.js`) | Каталог открывается внутри Telegram, вход по `initData` |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic | Python — лучший выбор для разбора XLS/XLSX и нечёткого сопоставления (xlrd, openpyxl, rapidfuzz) |
| БД | PostgreSQL 16 (+ `pg_trgm` для поиска) | Транзакционная атомарная публикация прайса, JSONB, триграммный поиск |
| Очереди/кэш | Redis 7 + arq | Фоновый разбор прайса, отправка уведомлений, rate-limit |
| Фото | Локальный том `media`, Pillow → WebP + миниатюры, отдаёт nginx | Просто и переносимо |
| Развёртывание | Docker Compose: `web` (nginx), `api`, `worker`, `bot`, `postgres`, `redis`, `mail` | Один сервер, HTTPS на внешнем прокси |

Архитектура — **модульный монолит**: один процесс API + один воркер, общий код, модули с чёткими границами.

## 2. Модули backend

```
backend/app/
  core/        config, db, security (хэши, токены), tenancy, rate-limit, audit
  auth/        клиенты: Telegram (Mini App initData + Login Widget), VK OAuth, MAX, email; сотрудники
  catalog/     категории, товары, фото, публичный каталог (поиск, фильтры, сортировка)
  pricing/     импорт прайса: парсер XLS/XLSX, профили колонок, нормализация, сопоставление, публикация, история
  orders/      оформление, статусы, история статусов, внутренние комментарии, экспорт XLSX
  customers/   CRM: профиль, объединение способов входа, заметки, история заказов
  notify/      Telegram Bot API, журнал уведомлений с защитой от дублей, inline-кнопки, webhook
  mailing/     рассылка прайса по почте
  modules/     реестр модулей и модули (flowers — «Цветы»), см. MODULES.md
```

## 3. Мультиарендность

Каждая бизнес-таблица содержит `tenant_id`. Арендатор определяется по домену или заголовку (`X-Tenant`), по умолчанию — `DEFAULT_TENANT`.
Все запросы идут через сервисы, которые всегда фильтруют по `tenant_id`; уникальные индексы составные (`tenant_id, ...`).
Telegram-бот, получатели уведомлений, пороги сопоставления и оформление хранятся в `tenants.settings` (токен бота — только в env).

## 4. Схема БД (основное)

```
tenants(id, slug UNIQUE, name, manager_name, settings JSONB, current_price_version_id → price_versions)

staff_users(id, tenant_id, email, password_hash, name, role[owner|admin|manager], telegram_id, is_active)
customers(id, tenant_id, name, phone, email, company, notes, created_at, last_seen_at)
auth_identities(id, tenant_id, customer_id, provider[telegram|vk|max|email], provider_uid,
                secret_hash NULL, verified_at, data JSONB)      UNIQUE(tenant_id, provider, provider_uid)
sessions(id, token_hash UNIQUE, subject_type[customer|staff], subject_id, tenant_id, expires_at, ip, ua)
email_tokens(id, tenant_id, email, purpose[verify|login|reset], token_hash, expires_at, used_at)

categories(id, tenant_id, parent_id NULL, name, slug, sort, is_active, match_keywords TEXT[])
products(id, tenant_id, title, aliases TEXT[], variety, country, color, stem_length_cm, pack_qty,
         price_unit[stem|bunch|pack|piece], attributes JSONB, description,
         locked_fields TEXT[],              -- поля, изменённые вручную: импорт их не перезаписывает
         is_active, created_at, updated_at)
product_categories(product_id, category_id, is_primary)
product_images(id, tenant_id, product_id, storage_key, variants JSONB, sort, is_main, credit)

price_versions(id, tenant_id, status[parsing|review|publishing|published|archived|failed],
               file_name, file_sha256, storage_key, profile_id, uploaded_by, uploaded_at,
               published_at, price_date, stats JSONB, error)
price_rows(id, version_id, sheet, row_index, raw JSONB, supplier_code, raw_name, group_name,
           parsed JSONB,                     -- name, variety, length, pack_qty, prices, unit, country, color
           match_product_id, confidence, match_reasons JSONB,
           decision[auto|confirmed|new|skip|pending], decided_by)
price_items(version_id, product_id, supplier_code, pack_qty, price_unit,
            price_per_stem, price_per_pack, raw_name)   PK(version_id, product_id)
import_profiles(id, tenant_id, name, header_signature, column_map JSONB, header_row, sheets)
match_memory(id, tenant_id, source_key, product_id, created_by, created_at)  UNIQUE(tenant_id, source_key)

orders(id, tenant_id, number, customer_id, status, contact JSONB, comment, desired_date,
       total, price_version_id, idempotency_key, created_at, updated_at)  UNIQUE(tenant_id, number)
order_items(id, order_id, product_id, title, pack_qty, price_unit, unit_price, qty, line_total, image_key)
order_status_history(id, order_id, from_status, to_status, staff_user_id, comment, created_at)
order_notes(id, order_id, staff_user_id, text, created_at)
customer_notes(id, customer_id, staff_user_id, text, created_at)

customer_points(id, tenant_id, customer_id, org_id NULL, title, address, contact_name, contact_phone, note, archived)
orders.org_id / point_id / chat_in_common      -- заказ ИП: для какого адреса и видна ли его ветка в общем чате
order_messages(id, customer_id, order_id NULL, org_id NULL, author, text, read_at, ...)

-- ИП (app/customers/orgs.py): одна организация клиента с несколькими адресами и людьми на адресах
customer_orgs(id, tenant_id, name, inn, owner_customer_id UNIQUE, manager_id)
customer_org_members(id, org_id, customer_id UNIQUE, role[owner|member], all_points, reads JSONB)
customer_org_member_points(member_id, point_id)            -- какие адреса раздал владелец
customer_org_invites(id, org_id, token_hash UNIQUE, point_ids JSONB, all_points, expires_at, used_at, revoked_at)

notification_log(id, tenant_id, dedup_key UNIQUE, channel, recipient, kind, ref_id, status, payload, error, sent_at)
audit_log(id, tenant_id, staff_user_id, action, entity, entity_id, data JSONB, ip, created_at)
```

### ИП с несколькими адресами
Людей в ИП добавляет только владелец — одноразовой ссылкой `/org-invite#<токен>` (токен во фрагменте, в БД — хеш,
7 дней) и сам раздаёт адреса или «все адреса». Видимость проверяет только `orgs.py`: человек на адресе видит заказы
и ветки своих адресов и свои заказы; владелец и «все адреса» — всё по ИП. Чаты: без заказа — общий чат ИП
(видят все), с заказом — ветка заказа (видят те, кто видит заказ); `chat_in_common` показывает ветку и в общем чате.
У менеджера ИП — одна запись в «Чатах» (на владельце) с суммарным непрочитанным, внутри — общий чат и ветки.
Непрочитанное у клиента — у каждого своё (`reads`: последний прочитанный id по ветке). Скидка ИП — скидка владельца,
менеджер ИП — менеджер владельца (переносится на людей и их открытые заказы). Обычные клиенты — без изменений.

### Атомарная публикация прайса

Каталог клиента — это `products` ⋈ `price_items` **текущей опубликованной версии** (`tenants.current_price_version_id`).
Импорт пишет только в `price_versions/price_rows` (черновик) — каталог не меняется.
Публикация — одна транзакция:
1. создать новые карточки (решение `new`), сохранить ручные решения в `match_memory`;
2. заполнить `price_items` новой версии;
3. обновить у карточек поля из прайса, кроме `locked_fields` (фото и ручные настройки не трогаются);
4. `is_active = true` для карточек в версии, `false` для остальных;
5. переключить `tenants.current_price_version_id`, статус старой версии → `archived`.

При ошибке транзакция откатывается — клиент видит прежний целостный каталог. История цен = `price_items` по всем версиям.

### Сопоставление позиций (итог 0–100%)

1. `match_memory` по коду поставщика или нормализованному названию → 100%.
2. Совпадение кода поставщика с позицией прошлой версии → 99%.
3. Иначе взвешенная оценка: сорт (токены после нормализации и транслитерации), вид/категория,
   длина (несовпадение длины — жёсткий штраф), разбанчовка, fuzzy-сходство (rapidfuzz token_set_ratio).
   Совпадение только по похожести названия без совпадения сорта/длины не даёт ≥ 95%.
4. Пороги `auto ≥ 95`, `review ≥ 80` — в `tenants.settings`, редактируются в админке.

## 5. Авторизация

* **Telegram Mini App** — `initData` проверяется HMAC-SHA256 (`WebAppData` + bot token), срок `auth_date` ≤ 24 ч.
* **Telegram Login Widget** (браузер) — проверка подписи SHA256(bot token).
* **VK ID** — OAuth 2.1 (authorization code + PKCE), обмен кода на сервере.
* **MAX** — подключается только через официальный механизм авторизации, когда приложение получит доступ; до этого провайдер выключен (без имитации).
* **Email** — регистрация с паролем (argon2/bcrypt), подтверждение и вход по ссылке через SMTP.
* Один `customer` — много `auth_identities`; привязка нового способа входа выполняется из авторизованной сессии.
* Сотрудники — отдельная таблица и роли; токены сессий хранятся в БД как SHA-256 хэш.

## 6. Порядок разработки

1. **Основа** — compose, БД и миграции, сессии/авторизация, публичный API каталога, мобильный каркас клиента.
2. **Каталог** — категории, карточки, фото, поиск, фильтры, корзина.
3. **Импорт Excel** — парсер, профили колонок, сопоставление, экран проверки, публикация, история.
4. **Заказы и CRM**.
5. **Telegram** — бот, уведомления, Mini App.
6. **Полировка** — тесты на реальных прайсах, безопасность, бэкапы, документация.
