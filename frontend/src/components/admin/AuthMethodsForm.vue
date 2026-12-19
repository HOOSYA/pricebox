<script setup lang="ts">
// Настройки → «Вход и регистрация» (разработчик): какие способы входа включены, ключи VK ID и бота MAX.
// Значения по умолчанию — из .env сервера; сохранённые здесь их перекрывают (в БД, секреты зашифрованы).
import { onMounted, ref } from 'vue'
import { adminApi } from '@/api/admin'
import { dateTime } from '@/api/format'
import BrandMark from '@/components/auth/BrandMark.vue'

interface Method { key: string; label: string; hint: string; on: boolean }
interface Cfg {
  methods: Method[]
  vk: { client_id: string; source: '' | 'db' | 'env'; redirect_uri: string; ready: boolean }
  max: { username: string; has_token: boolean; source: '' | 'db' | 'env'; webhook: string; connected_at: string | null; error: string | null; ready: boolean }
  telegram: { ready: boolean; username: string }
  email_ready: boolean
  can_store: boolean
}

const cfg = ref<Cfg | null>(null)
const vkId = ref('')
const maxToken = ref('')
const busy = ref('')
const err = ref('')
const ok = ref('')
const SRC = { db: 'сохранено здесь', env: 'из .env сервера', '': 'не задано' }
const GROUPS: { title: string; keys: string[] }[] = [
  { title: 'Почта', keys: ['email', 'email_magic', 'email_password'] },
  { title: 'Telegram', keys: ['telegram', 'telegram_widget'] },
  { title: 'VK ID', keys: ['vk', 'vk_email', 'vk_phone'] },
  { title: 'MAX', keys: ['max'] },
]
const m = (k: string) => cfg.value?.methods.find((x) => x.key === k)

async function load() {
  cfg.value = await adminApi<Cfg>('/admin/dev/auth')
  vkId.value = cfg.value.vk.source === 'db' ? cfg.value.vk.client_id : ''
}
async function run(key: string, fn: () => Promise<Cfg>, done?: string) {
  busy.value = key; err.value = ''; ok.value = ''
  try { cfg.value = await fn(); if (done) ok.value = done } catch (e) { err.value = (e as Error).message } finally { busy.value = '' }
}
const put = (body: Record<string, unknown>, done?: string) => run('save', () => adminApi<Cfg>('/admin/dev/auth', { method: 'PUT', body }), done)
const toggle = (k: string, on: boolean) => put({ methods: { [k]: on } })
const saveVk = () => put({ vk_client_id: vkId.value.trim() }, vkId.value.trim() ? 'ID приложения VK сохранён' : 'Используется значение из .env')
const saveMax = () => run('max', async () => {
  const r = await adminApi<Cfg>('/admin/dev/auth', { method: 'PUT', body: { max_token: maxToken.value.trim() } })
  maxToken.value = ''
  return r.max.has_token ? adminApi<Cfg>('/admin/dev/auth/max/connect', { method: 'POST' }) : r
}, 'Бот MAX подключён')
const connectMax = () => run('max', () => adminApi<Cfg>('/admin/dev/auth/max/connect', { method: 'POST' }), 'Вебхук MAX обновлён')
const copy = (t: string) => navigator.clipboard?.writeText(t)
onMounted(() => load().catch((e) => { err.value = (e as Error).message }))
</script>

<template>
  <div v-if="cfg" class="grid min-w-0 grid-cols-1 gap-4 [&>*]:min-w-0">
    <section class="card p-5">
      <p class="text-lg font-semibold">Способы входа</p>
      <p class="mt-1 text-sm muted">Способы входа на странице входа. У клиента один аккаунт на все способы.</p>
      <div v-for="g in GROUPS" :key="g.title" class="mt-4">
        <p class="mb-1.5 text-xs font-semibold uppercase tracking-wider muted">{{ g.title }}</p>
        <div class="divide-y divide-wine-50 rounded-2xl border border-wine-100 dark:divide-night-line dark:border-night-line">
          <label v-for="k in g.keys" :key="k" class="flex items-start gap-4 p-3.5" :class="k !== g.keys[0] && !m(g.keys[0])?.on ? 'opacity-50' : ''">
            <div class="min-w-0 flex-1">
              <p class="text-sm font-semibold">{{ m(k)?.label }}</p>
              <p class="text-xs muted">{{ m(k)?.hint }}</p>
            </div>
            <input type="checkbox" class="mt-0.5 h-5 w-5 shrink-0 accent-wine-700" :checked="m(k)?.on" :disabled="busy !== ''"
              @change="toggle(k, ($event.target as HTMLInputElement).checked)" />
          </label>
        </div>
      </div>
      <p v-if="!cfg.email_ready" class="mt-3 text-xs font-medium text-amber-700 dark:text-amber-300">Почта не настроена: вход по ссылке и восстановление пароля не работают (вкладка «Подключения»).</p>
      <p v-if="!cfg.telegram.ready" class="mt-1 text-xs font-medium text-amber-700 dark:text-amber-300">Бот Telegram не подключён — вход через Telegram скрыт (вкладка «Подключения»).</p>
    </section>

    <section class="card p-5">
      <div class="flex items-center gap-3">
        <BrandMark name="vk" />
        <div class="min-w-0 flex-1"><p class="text-lg font-semibold">VK ID</p>
          <p class="text-xs" :class="cfg.vk.ready ? 'text-emerald-700 dark:text-emerald-400' : 'muted'">{{ cfg.vk.ready ? `Приложение ${cfg.vk.client_id} · ${SRC[cfg.vk.source]}` : 'не настроено' }}</p></div>
      </div>
      <ol class="mt-4 list-decimal space-y-1 pl-5 text-sm">
        <li>Откройте кабинет <a href="https://id.vk.com/about/business/go" target="_blank" rel="noopener" class="font-semibold text-wine-700 underline dark:text-wine-300">VK ID для бизнеса</a> и создайте приложение типа «Web».</li>
        <li>Базовый домен — <b>{{ cfg.vk.redirect_uri.split('/')[2] }}</b>, доверенный Redirect URL — адрес ниже.</li>
        <li>В разделе доступов включите «Почта» (и «Телефон», если профиль бизнеса подтверждён).</li>
        <li>Скопируйте «ID приложения» и вставьте сюда. Секретный ключ не нужен: вход защищён PKCE.</li>
      </ol>
      <div class="mt-3 flex items-center gap-2 rounded-xl bg-wine-50/60 px-3 py-2 text-xs dark:bg-night-line">
        <code class="min-w-0 flex-1 truncate">{{ cfg.vk.redirect_uri }}</code>
        <button class="btn-ghost h-8 px-3 text-xs" @click="copy(cfg.vk.redirect_uri)">Копировать</button>
      </div>
      <form class="mt-3 flex gap-2" @submit.prevent="saveVk">
        <input v-model="vkId" class="input flex-1" inputmode="numeric" pattern="\d*" :placeholder="cfg.vk.source === 'env' ? `ID из .env: ${cfg.vk.client_id}` : 'ID приложения, например 51234567'" />
        <button class="btn-primary px-5" :disabled="busy !== ''">Сохранить</button>
      </form>
    </section>

    <section class="card p-5">
      <div class="flex items-center gap-3">
        <BrandMark name="max" />
        <div class="min-w-0 flex-1"><p class="text-lg font-semibold">MAX</p>
          <p class="text-xs" :class="cfg.max.ready && !cfg.max.error ? 'text-emerald-700 dark:text-emerald-400' : 'muted'">
            <template v-if="cfg.max.has_token">Бот {{ cfg.max.username ? '@' + cfg.max.username : '' }} · токен {{ SRC[cfg.max.source] }}<template v-if="cfg.max.connected_at"> · вебхук {{ dateTime(cfg.max.connected_at) }}</template></template>
            <template v-else>не настроен</template>
          </p></div>
      </div>
      <p v-if="cfg.max.error" class="mt-3 rounded-xl bg-red-50 p-3 text-sm text-red-800 dark:bg-red-900/20 dark:text-red-200">Ошибка подключения: {{ cfg.max.error }}</p>
      <ol class="mt-4 list-decimal space-y-1 pl-5 text-sm">
        <li>Зарегистрируйте организацию или ИП на <a href="https://business.max.ru/self" target="_blank" rel="noopener" class="font-semibold text-wine-700 underline dark:text-wine-300">business.max.ru</a> (подтверждение через Госуслуги или банк).</li>
        <li>В разделе «Чат-боты» создайте бота и скопируйте токен. Бот станет доступен клиентам после модерации MAX.</li>
        <li>Вставьте токен — сервер проверит его и сам подпишется на события.</li>
      </ol>
      <p class="mt-2 text-xs muted">Клиент подтверждает вход в боте MAX. В мини-приложении MAX вход автоматический.</p>
      <form class="mt-3 flex gap-2" @submit.prevent="saveMax">
        <input v-model="maxToken" class="input flex-1" type="password" autocomplete="off" :placeholder="cfg.max.has_token ? 'Новый токен (текущий скрыт)' : 'Токен бота MAX'" :disabled="!cfg.can_store" />
        <button class="btn-primary px-5" :disabled="busy !== '' || !maxToken.trim()">Сохранить</button>
      </form>
      <p v-if="!cfg.can_store" class="mt-1 text-xs text-amber-700 dark:text-amber-300">На сервере не задан SECRETS_KEY — токен можно указать только в .env (MAX_BOT_TOKEN).</p>
      <div class="mt-3 flex flex-wrap gap-2">
        <button v-if="cfg.max.has_token" class="btn-ghost h-10 px-4 text-sm" :disabled="busy !== ''" @click="connectMax">{{ busy === 'max' ? 'Проверяем…' : 'Проверить и переподключить' }}</button>
        <button v-if="cfg.max.source === 'db'" class="btn-ghost h-10 px-4 text-sm" :disabled="busy !== ''" @click="put({ max_token: '' }, 'Сохранённый токен удалён')">Удалить токен</button>
      </div>
      <p class="mt-3 text-xs muted">Адрес вебхука: <code class="break-all">{{ cfg.max.webhook }}</code></p>
    </section>

    <section class="card p-5">
      <div class="flex items-center gap-3">
        <BrandMark name="telegram" />
        <div class="min-w-0 flex-1"><p class="text-lg font-semibold">Telegram</p>
          <p class="text-xs muted">{{ cfg.telegram.ready ? `Бот @${cfg.telegram.username} — настраивается во вкладке «Подключения»` : 'Бот не подключён' }}</p></div>
      </div>
      <p class="mt-3 text-sm">Вход через бота работает сразу. Для кнопки-виджета Telegram отправьте <code>@BotFather</code> команду <code>/setdomain</code> и укажите домен сайта, затем включите «Кнопка-виджет Telegram» выше.</p>
    </section>

    <p v-if="err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
    <p v-if="ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ ok }}</p>
  </div>
  <p v-else-if="err" class="mt-4 text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
</template>
