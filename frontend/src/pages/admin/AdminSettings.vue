<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { lazy } from '@/router/lazy'
import { useRoute, useRouter } from 'vue-router'
import { adminApi, can as hasPerm } from '@/api/admin'
import { dateTime } from '@/api/format'
import Icon from '@/components/Icon.vue'
import OrderingWindow, { type Window } from '@/components/admin/OrderingWindow.vue'
import ClientRules, { type Rules } from '@/components/admin/ClientRules.vue'
import DeliverySettings from '@/components/admin/DeliverySettings.vue'
import BotCard, { type BotStatus } from '@/components/admin/BotCard.vue'
// Большие разделы — отдельными файлами, грузятся при открытии (страница настроек была самой тяжёлой в управлении,
// а открывают чаще всего «Профиль» и «Приём заказов»)
const part = (load: () => Promise<any>) => defineAsyncComponent({ loader: lazy(load), delay: 150 })
const CompanyForm = part(() => import('@/components/admin/CompanyForm.vue'))
const SiteForm = part(() => import('@/components/admin/SiteForm.vue'))
const ModulesForm = part(() => import('@/components/admin/ModulesForm.vue'))
const BotTextsForm = part(() => import('@/components/admin/BotTextsForm.vue'))
const SmtpForm = part(() => import('@/components/admin/SmtpForm.vue'))
const PermsMatrix = part(() => import('@/components/admin/PermsMatrix.vue'))
const BackupsForm = part(() => import('@/components/admin/BackupsForm.vue'))
const AuthMethodsForm = part(() => import('@/components/admin/AuthMethodsForm.vue'))
import { openLink } from '@/composables/telegram'
import { useStaffPush } from '@/composables/staffPush'

interface Staff { id: number; email: string; name: string; role: 'developer' | 'owner' | 'admin' | 'manager' | 'purchasing' | 'storekeeper'; role_label: string; telegram_id: string | null; is_active: boolean; last_login_at: string | null; account: string | null; customer_id?: number | null; perms?: string[] }
interface Integr {
  telegram: BotStatus
  telegram_staff: BotStatus
  can_store_tokens: boolean
  fcm: { configured: boolean; project_id: string | null; client_email: string | null }
  smtp: { configured: boolean; builtin: boolean; from: string; relay: string | null
    dns: { domain: string; spf: string; dkim_name: string; dkim: string | null; dmarc_name: string; dmarc: string } | null }
}
interface Recip { chat_id: string; name: string }

type Sec = 'account' | 'company' | 'site' | 'modules' | 'bot_texts' | 'ordering' | 'delivery' | 'telegram' | 'staff' | 'dev' | 'login' | 'access' | 'perms' | 'backups' | 'crocus'
const route = useRoute()
const router = useRouter()
const me = ref<Staff | null>(null)
const integ = ref<Integr | null>(null)
const staff = ref<Staff[]>([])
const siteHost = location.host
const isDev = computed(() => me.value?.role === 'developer')
const isOwner = computed(() => isDev.value || me.value?.role === 'owner')
/** Разработчика меняет только разработчик, владельца — владелец или разработчик (как на сервере). */
const canTouch = (role: string) => role === 'developer' ? isDev.value : role === 'owner' ? (isDev.value || me.value?.role === 'owner') : true
/** Права приходят с сервера и настраиваются разработчиком во вкладке «Права» */
const can = (p: string) => hasPerm(me.value, p)
const canAdmin = computed(() => can('staff'))

const msg = reactive<Record<string, { ok?: string; err?: string }>>({ account: {}, ordering: {}, telegram: {}, fcm: {}, recips: {}, mail: {}, staff: {}, access: {} })
const busy = ref('')
async function run(key: string, fn: () => Promise<unknown>, ok?: string) {
  busy.value = key; msg[key] = {}
  try { await fn(); if (ok) msg[key] = { ok } } catch (e) { msg[key] = { err: (e as Error).message } } finally { busy.value = '' }
}

// ---------- аккаунт (вход один — аккаунт сайта; здесь только имя и уведомления)
const acc = reactive({ name: '' })
async function loadMe() {
  me.value = await adminApi<Staff>('/admin/auth/account')
  acc.name = me.value.name
}
const saveAccount = () => run('account', async () => {
  me.value = await adminApi<Staff>('/admin/auth/account', { method: 'PATCH', body: { name: acc.name } })
}, 'Сохранено')
const setNotify = (on: boolean) => run('account', async () => {
  me.value = await adminApi<Staff>('/admin/auth/account', { method: 'PATCH', body: { notify: on } })
}, on ? 'Новые заказы будут приходить вам в Telegram' : 'Уведомления в Telegram выключены')

// ---------- уведомления управления на это устройство (push) — работают и без Telegram
const sp = useStaffPush()

// ---------- какие уведомления присылать мне
const notify = ref<{ notify: Record<string, boolean>; events: Record<string, string> } | null>(null)
async function loadNotify() { notify.value = await adminApi('/admin/me/notify') }
const setEvent = (k: string, on: boolean) => run('account', async () => {
  const r = await adminApi<{ notify: Record<string, boolean> }>('/admin/me/notify', { method: 'PUT', body: { events: { [k]: on } } })
  if (notify.value) notify.value.notify = r.notify
})

// ---------- приём заказов: общий (старший) и для своих клиентов (менеджер)
interface Ordering { shop: Window; mine: Window | null; can_edit_shop: boolean; state_shop: { open: boolean; message: string }; state_mine: { open: boolean; message: string } | null; show_item_marks: boolean }
const ordering = ref<Ordering | null>(null)
async function loadOrdering() {
  ordering.value = await adminApi<Ordering>('/admin/ordering')
  clientRules.value = await adminApi<RulesResp>('/admin/client-rules').catch(() => null)
}
interface RulesResp { shop: Rules; mine: Rules | null; mine_set: Partial<Rules> | null; can_edit_shop: boolean }
const clientRules = ref<RulesResp | null>(null)
const saveRules = (scope: 'shop' | 'mine', rules: Partial<Rules>, reset = false) => run('ordering', async () => {
  clientRules.value = await adminApi<RulesResp>(`/admin/client-rules/${scope}`, { method: 'PUT', body: { rules, reset } })
}, 'Сохранено')
const saveWindow = (scope: 'shop' | 'mine', w: Window) => run('ordering', async () => {
  ordering.value = await adminApi<Ordering>(`/admin/ordering/${scope}`, { method: 'PUT', body: w })
}, 'Сохранено')
const saveMarks = (on: boolean) => run('ordering', async () => {
  ordering.value = await adminApi<Ordering>('/admin/ordering-marks', { method: 'PUT', body: { on } })
}, 'Сохранено')

// ---------- Telegram
const recips = ref<Recip[]>([])
async function loadInteg() { integ.value = await adminApi<Integr>('/admin/integrations') }
const tgInfo = ref<{ configured: boolean; username: string | null; staff_bot: boolean } | null>(null)
async function loadRecips() {
  const r = await adminApi<{ recipients: Recip[]; configured: boolean; username: string | null; staff_bot: boolean }>('/admin/telegram')
  recips.value = r.recipients; tgInfo.value = r
}
const reconnect = (bot: 'client' | 'staff') => run('telegram', async () => {
  integ.value = await adminApi<Integr>('/admin/integrations/telegram/connect', { method: 'POST', query: { bot } })
}, 'Бот переподключён')
const cards = reactive<Record<string, InstanceType<typeof BotCard> | null>>({ client: null, staff: null })
const saveBot = (bot: 'client' | 'staff', token: string) => run('telegram', async () => {
  integ.value = await adminApi<Integr>(`/admin/integrations/bots/${bot}`, { method: 'PUT', body: { token } })
  cards[bot]?.done()
}, 'Токен сохранён — бот заработает в течение минуты')
const removeBot = (bot: 'client' | 'staff') => {
  if (!confirm(bot === 'staff' ? 'Отключить бота сотрудников? Уведомления пойдут через клиентского бота.' : 'Убрать токен клиентского бота из админки?')) return
  run('telegram', async () => { integ.value = await adminApi<Integr>(`/admin/integrations/bots/${bot}`, { method: 'DELETE' }) }, 'Бот отключён')
}

// ---------- push в приложение Android (Firebase): ключ сервисного аккаунта — только файлом, обратно не отдаётся
const fcmFile = ref<HTMLInputElement | null>(null)
async function uploadFcm(e: Event) {
  const el = e.target as HTMLInputElement
  const f = el.files?.[0]
  el.value = ''
  if (!f) return
  const key = await f.text()
  run('fcm', async () => { integ.value = await adminApi<Integr>('/admin/integrations/fcm', { method: 'PUT', body: { key } }) },
    'Ключ сохранён — уведомления в приложении включены')
}
const removeFcm = () => {
  if (!confirm('Отключить уведомления в приложении Android?')) return
  run('fcm', async () => { integ.value = await adminApi<Integr>('/admin/integrations/fcm', { method: 'DELETE' }) }, 'Отключено')
}

// ---------- привязка своего Telegram через бота сотрудников
const linking = ref(false)
let linkTimer: number | undefined
const linkTelegram = () => run('account', async () => {
  const r = await adminApi<{ url: string; ttl: number }>('/admin/auth/telegram-link', { method: 'POST' })
  openLink(r.url)
  linking.value = true
  const until = Date.now() + r.ttl * 1000
  clearInterval(linkTimer)
  linkTimer = window.setInterval(async () => {
    if (Date.now() > until) { clearInterval(linkTimer); linking.value = false; return }
    const a = await adminApi<Staff>('/admin/auth/account').catch(() => null)
    if (a?.telegram_id) {
      clearInterval(linkTimer); linking.value = false; me.value = a
      msg.account = { ok: 'Telegram подключён — уведомления будут приходить в бота' }
      loadNotify()
    }
  }, 3000)
})
onBeforeUnmount(() => clearInterval(linkTimer))
const saveRecips = () => run('recips', async () => {
  const clean = recips.value.map((r) => ({ chat_id: r.chat_id.trim(), name: r.name.trim() })).filter((r) => r.chat_id)
  if (clean.some((r) => !/^-?\d{3,20}$/.test(r.chat_id))) throw new Error('Telegram ID — это число (у групп начинается с «-100»)')
  recips.value = (await adminApi<{ recipients: Recip[] }>('/admin/telegram', { method: 'PUT', body: { recipients: clean } })).recipients
}, 'Получатели сохранены')
const testResults = ref<{ chat_id: string; ok: boolean; error?: string }[]>([])
const sendTest = () => run('recips', async () => { testResults.value = (await adminApi<{ results: typeof testResults.value }>('/admin/telegram/test', { method: 'POST' })).results })
const tgReceivers = computed(() => staff.value.filter((s) => s.telegram_id && s.is_active))

// ---------- почта (форма — в SmtpForm)
const copy = (t: string) => navigator.clipboard?.writeText(t)

// ---------- доступ клиентов (разработчик): подтверждение почты и одобрение регистраций
interface Access { email_verify: boolean; approval: boolean; notify_email: boolean; email_ready: boolean }
const accessCfg = ref<Access | null>(null)
async function loadAccess() { accessCfg.value = await adminApi<Access>('/admin/dev/access') }
const setAccess = (patch: Partial<Access>) => run('access', async () => {
  const a = { ...accessCfg.value!, ...patch }
  accessCfg.value = await adminApi<Access>('/admin/dev/access', { method: 'PUT', body: { email_verify: a.email_verify, approval: a.approval, notify_email: a.notify_email } })
}, 'Сохранено')

// ---------- сотрудники: приглашение ссылкой, роли
const inviteRole = ref<'manager' | 'admin' | 'owner' | 'purchasing' | 'storekeeper' | 'developer'>('manager')
const invite = ref<{ url: string; role_label: string; days: number } | null>(null)
const copied = ref(false)
async function loadStaff() { staff.value = (await adminApi<{ items: Staff[] }>('/admin/staff')).items }
const makeInvite = () => run('staff', async () => {
  copied.value = false
  invite.value = await adminApi('/admin/staff/invites', { method: 'POST', body: { role: inviteRole.value } })
})
async function copyInvite() { if (invite.value) { await navigator.clipboard?.writeText(invite.value.url); copied.value = true } }
const setRole = (s: Staff, role: string) => run('staff', async () => { await adminApi(`/admin/staff/${s.id}`, { method: 'PATCH', body: { role } }); await loadStaff() }, 'Роль изменена')
const toggleStaff = (s: Staff) => {
  if (s.is_active && !confirm(`Отключить доступ к управлению для «${s.account || s.name || s.email}»?`)) return
  run('staff', async () => { await adminApi(`/admin/staff/${s.id}`, { method: 'PATCH', body: { is_active: !s.is_active } }); await loadStaff() })
}

const loadErr = ref('')
async function loadAll() {
  loadErr.value = ''
  try { await loadMe() } catch (e) { loadErr.value = (e as Error).message; return }
  await Promise.all([isDev.value ? loadInteg().catch(() => {}) : null, isDev.value ? loadAccess().catch(() => {}) : null, loadRecips().catch(() => {}), loadStaff().catch(() => {}),
    loadNotify().catch(() => {}), loadOrdering().catch(() => {})])
}
onMounted(loadAll)
interface Item { k: Sec; l: string; d: string; icon: string; dot?: string; to?: string }
/** точка у «Подключений»: красная — не работает, жёлтая — работает не идеально */
const dotIntegr = computed(() => {
  const i = integ.value
  if (!i) return undefined
  if ((i.telegram.configured && !i.telegram.reachable) || !i.smtp.configured) return 'bg-red-500'
  if (!i.telegram.reachable || (i.smtp.builtin && !i.smtp.relay)) return 'bg-amber-400'
  return undefined
})
const GROUPS = computed(() => [
  { title: 'Личное', items: [
    { k: 'account', l: 'Профиль', d: 'Имя, Telegram, мои уведомления', icon: 'user' },
  ] },
  { title: 'Компания', items: [
    ...(can('company') ? [
      { k: 'company', l: 'Компания', d: 'Название, логотип, цвет, контакты', icon: 'store' },
      // домен и HTTPS общие для сервера — только владелец и разработчик (как на сервере)
      ...(isOwner.value ? [{ k: 'site', l: 'Адрес сайта', d: 'Домен и HTTPS', icon: 'globe' }] : []),
      { k: 'modules', l: 'Модули', d: 'Дополнительные возможности', icon: 'grid' },
      { k: 'bot_texts', l: 'Тексты ботов', d: 'Сообщения, кнопки и описание бота', icon: 'chat' },
    ] : []),
    ...(can('orders') || can('ordering_shop') ? [{ k: 'ordering', l: 'Приём заказов', d: 'Дни, часы, правка клиентом', icon: 'clock' }] : []),
    ...(can('delivery') || can('orders') ? [{ k: 'delivery', l: 'Доставка', d: 'Дни, адрес склада, подсказки', icon: 'truck' }] : []),
    ...(can('notify_settings') ? [{ k: 'telegram', l: 'Оповещения', d: 'Кому приходят заказы', icon: 'send' }] : []),
    ...(can('staff') || can('orders') ? [{ k: 'staff', l: 'Сотрудники', d: 'Приглашения и роли', icon: 'users' }] : []),
    ...(isOwner.value ? [{ k: 'backups', l: 'Резервные копии', d: 'Копии базы и восстановление', icon: 'box' }] : []),
  ] },
  ...(isDev.value ? [{ title: 'Система', items: [
    { k: 'dev', l: 'Подключения', d: 'Боты Telegram и почта', icon: 'globe', dot: dotIntegr.value },
    { k: 'login', l: 'Вход и регистрация', d: 'Способы входа', icon: 'logout' },
    { k: 'access', l: 'Доступ клиентов', d: 'Подтверждение и одобрение', icon: 'check' },
    { k: 'perms', l: 'Права ролей', d: 'Что доступно каждой роли', icon: 'settings' },
    { k: 'crocus', l: 'Каталог Crocus', d: 'Срезка поставщика — тест', icon: 'flower', to: '/admin/dev/crocus' },
  ] }] : []),
].filter((g) => g.items.length) as { title: string; items: Item[] }[])
const ALL = computed(() => GROUPS.value.flatMap((g) => g.items))
/** раздел выбран явно (?s=…); на телефоне без него показываем список разделов */
const picked = computed(() => ALL.value.some((x) => x.k === route.query.s))
const tab = computed<Sec>(() => (picked.value ? route.query.s : 'account') as Sec)
const cur = computed(() => ALL.value.find((x) => x.k === tab.value) ?? ALL.value[0])
function open(k: Sec) {
  const link = ALL.value.find((x) => x.k === k)?.to
  if (link) { router.push(link); return }
  const to = { query: { ...route.query, s: k } }
  if (picked.value) router.replace(to); else router.push(to)
  window.scrollTo({ top: 0 })
}
/** широкий раздел (редактор ботов) — во всю ширину, без меню настроек */
const wide = computed(() => picked.value && tab.value === 'bot_texts')
const back = () => router.replace({ query: {} })
const initials = (s: Staff) => (s.account || s.name || s.email || '?').trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join('').toUpperCase()
</script>

<template>
  <div :class="wide ? '' : 'xl:grid xl:grid-cols-[240px_minmax(0,1fr)] xl:gap-10'">
    <!-- ===== Меню разделов: колонка на широком экране, список на телефоне ===== -->
    <aside :class="wide ? 'hidden' : picked ? 'hidden xl:block' : ''">
      <h1 class="h-serif text-3xl">Настройки</h1>
      <nav class="mt-5 space-y-6 xl:sticky xl:top-6">
        <div v-for="g in GROUPS" :key="g.title">
          <p class="mb-2 px-3 text-[11px] font-semibold uppercase tracking-wider muted">{{ g.title }}</p>
          <!-- телефон/планшет: карточка-список как в настройках системы -->
          <ul class="card divide-y divide-wine-50 overflow-hidden dark:divide-night-line xl:hidden">
            <li v-for="it in g.items" :key="it.k">
              <button class="flex w-full items-center gap-3 px-4 py-3.5 text-left active:bg-wine-50 dark:active:bg-night-line" @click="open(it.k)">
                <span class="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon :name="it.icon" :size="18" /></span>
                <span class="min-w-0 flex-1">
                  <span class="block font-medium">{{ it.l }}</span>
                  <span class="block truncate text-xs muted">{{ it.d }}</span>
                </span>
                <span v-if="it.dot" class="h-2 w-2 shrink-0 rounded-full" :class="it.dot" />
                <span v-if="it.k === 'staff' && staff.length" class="text-sm muted">{{ staff.filter((s) => s.is_active).length }}</span>
                <Icon name="chevron" :size="16" class="shrink-0 muted" />
              </button>
            </li>
          </ul>
          <!-- широкий экран: компактное меню -->
          <ul class="hidden space-y-0.5 xl:block">
            <li v-for="it in g.items" :key="it.k">
              <button class="flex h-10 w-full items-center gap-3 rounded-xl px-3 text-left text-sm transition"
                :class="tab === it.k ? 'bg-wine-50 font-semibold text-wine-800 dark:bg-night-line dark:text-wine-50' : 'text-ink-soft hover:bg-wine-50/60 hover:text-ink dark:text-wine-200/70 dark:hover:bg-night-line/60 dark:hover:text-wine-50'"
                @click="open(it.k)">
                <Icon :name="it.icon" :size="17" class="shrink-0" />
                <span class="min-w-0 flex-1 truncate">{{ it.l }}</span>
                <span v-if="it.dot" class="h-2 w-2 shrink-0 rounded-full" :class="it.dot" />
              </button>
            </li>
          </ul>
        </div>
      </nav>
    </aside>

    <!-- ===== Содержимое раздела ===== -->
    <div v-if="cur" class="min-w-0" :class="picked ? '' : 'hidden xl:block'">
      <button class="-ml-1 mb-3 inline-flex h-9 items-center gap-1 rounded-full pr-3 text-sm font-medium text-wine-700 dark:text-wine-300" :class="wide ? '' : 'xl:hidden'" @click="back">
        <Icon name="back" :size="18" />Настройки
      </button>
      <header class="mb-5 xl:mt-1">
        <h2 class="text-2xl font-semibold tracking-tight">{{ cur.l }}</h2>
        <p class="mt-0.5 text-sm muted">{{ cur.d }}</p>
      </header>

      <div :class="tab === 'bot_texts' ? 'max-w-6xl' : tab === 'perms' ? 'max-w-5xl' : 'max-w-3xl'">
        <CompanyForm v-if="tab === 'company'" />
        <SiteForm v-if="tab === 'site'" />
        <ModulesForm v-if="tab === 'modules'" />
        <BotTextsForm v-if="tab === 'bot_texts'" />
        <AuthMethodsForm v-if="tab === 'login' && isDev" />
        <PermsMatrix v-if="tab === 'perms' && isDev" />
        <BackupsForm v-if="tab === 'backups' && isOwner" />

        <div v-if="loadErr && !me" class="card flex flex-wrap items-center gap-3 p-5 text-sm" role="alert">
          <span class="min-w-0 flex-1">{{ loadErr }}</span>
          <button class="btn-ghost h-10 px-4 text-sm" @click="loadAll">Повторить</button>
        </div>
        <!-- ===== Профиль ===== -->
        <div v-if="tab === 'account' && me" class="grid gap-4">
          <section class="card p-5">
            <div class="flex items-center gap-4">
              <span class="grid h-14 w-14 shrink-0 place-items-center rounded-2xl bg-wine-700 text-lg font-semibold text-white dark:bg-wine-600">{{ initials(me) }}</span>
              <div class="min-w-0">
                <p class="truncate text-lg font-semibold">{{ me.account || me.name || 'Сотрудник' }}</p>
                <p class="text-sm muted">{{ me.role_label }}</p>
              </div>
            </div>
            <form class="mt-6 border-t border-wine-50 pt-5 dark:border-night-line" @submit.prevent="saveAccount">
              <label class="block text-sm font-medium" for="acc-name">Имя для клиентов</label>
              <p class="text-xs muted">Видно в заказах и ответах</p>
              <div class="mt-2 flex gap-2">
                <input id="acc-name" v-model="acc.name" class="input h-11 min-w-0 flex-1" maxlength="200" placeholder="Например, Анна" />
                <button class="h-11 px-5" :class="acc.name === me.name ? 'btn-ghost' : 'btn-primary'" :disabled="busy === 'account' || acc.name === me.name">Сохранить</button>
              </div>
            </form>
          </section>

          <section class="card p-5">
            <div class="flex flex-wrap items-center gap-4">
              <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-sky-50 text-sky-700 dark:bg-sky-900/30 dark:text-sky-300"><Icon name="send" /></span>
              <div class="min-w-0 flex-1">
                <p class="font-semibold">Telegram</p>
                <p v-if="me.telegram_id" class="flex items-center gap-1.5 text-sm text-emerald-700 dark:text-emerald-400"><span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />Подключён</p>
                <p v-else-if="linking" class="text-sm muted">Нажмите «Старт» в боте — страница обновится сама</p>
                <p v-else class="text-sm muted">Не подключён — заказы будут приходить сюда</p>
              </div>
              <button v-if="me.telegram_id" class="btn-ghost h-10 text-sm" :disabled="busy === 'account'" @click="setNotify(false)">Отключить</button>
              <button v-else class="btn-primary h-10 text-sm" :disabled="busy === 'account'" @click="linkTelegram">{{ linking ? 'Открыть бота ещё раз' : 'Подключить' }}</button>
            </div>
            <button v-if="!me.telegram_id && me.customer_id" class="mt-3 text-sm font-medium text-wine-700 dark:text-wine-300" :disabled="busy === 'account'" @click="setNotify(true)">Использовать Telegram, с которым вы входите на сайт</button>

            <div v-if="(me.telegram_id || sp.state.value === 'on') && notify" class="mt-5 border-t border-wine-50 pt-4 dark:border-night-line">
              <p class="text-sm font-medium">Что присылать</p>
              <p class="text-xs muted">Только по вашим клиентам</p>
              <ul class="mt-2">
                <li v-for="(label, k) in notify.events" :key="k">
                  <label class="flex cursor-pointer items-center justify-between gap-3 py-2 text-sm">
                    <span>{{ label }}</span>
                    <input type="checkbox" class="toggle" :checked="notify.notify[k]" :disabled="busy === 'account'" @change="setEvent(String(k), ($event.target as HTMLInputElement).checked)" />
                  </label>
                </li>
              </ul>
            </div>
          </section>
          <section class="card p-5">
            <div class="flex flex-wrap items-center gap-4">
              <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-amber-50 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300"><Icon name="bell" /></span>
              <div class="min-w-0 flex-1">
                <p class="font-semibold">Уведомления на это устройство</p>
                <p v-if="sp.state.value === 'on'" class="flex items-center gap-1.5 text-sm text-emerald-700 dark:text-emerald-400"><span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />Включены<template v-if="sp.devices.value > 1"> · устройств: {{ sp.devices.value }}</template></p>
                <p v-else-if="sp.state.value === 'denied'" class="text-sm muted">Запрещены в настройках браузера или телефона — разрешите уведомления для сайта</p>
                <p v-else-if="sp.state.value === 'ios-install'" class="text-sm muted">На iPhone: «Поделиться» → «На экран „Домой“», откройте оттуда и включите</p>
                <p v-else-if="sp.state.value === 'unsupported'" class="text-sm muted">Этот браузер не умеет push-уведомления</p>
                <p v-else class="text-sm muted">Новые заказы и сообщения клиентов — на телефон или компьютер, даже без Telegram</p>
              </div>
              <button v-if="sp.state.value === 'on'" class="btn-ghost h-10 text-sm" :disabled="sp.busy.value" @click="sp.disable">Выключить</button>
              <button v-else-if="sp.state.value === 'off'" class="btn-primary h-10 text-sm" :disabled="sp.busy.value" @click="sp.enable">Получать уведомления на это устройство</button>
            </div>
            <p v-if="sp.error.value" class="mt-2 text-sm text-red-700 dark:text-red-300">{{ sp.error.value }}</p>
            <p v-if="sp.email.value" class="mt-3 text-xs muted">Если новый заказ или сообщение клиента не дойдёт ни в Telegram, ни на устройство, придёт письмо на почту (не чаще раза в 10 минут по одному заказу).</p>
          </section>
          <p v-if="msg.account.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.account.err }}</p>
          <p v-if="msg.account.ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.account.ok }}</p>
        </div>

        <!-- ===== Приём заказов ===== -->
        <DeliverySettings v-if="tab === 'delivery'" />

        <div v-if="tab === 'ordering' && ordering" class="grid gap-4">
          <OrderingWindow :model-value="ordering.shop" title="Для всех клиентов" :state="ordering.state_shop"
            hint="Общие дни и часы приёма заказов."
            :disabled="!ordering.can_edit_shop" :busy="busy === 'ordering'" @save="saveWindow('shop', $event)" />
          <OrderingWindow v-if="ordering.mine" :model-value="ordering.mine" title="Для моих клиентов" :state="ordering.state_mine"
            hint="Дополнительно к общему — например, только по вторникам."
            :busy="busy === 'ordering'" @save="saveWindow('mine', $event)" />
          <section class="card flex items-start gap-4 p-5">
            <span class="min-w-0 flex-1">
              <span class="block font-semibold">Показывать клиенту отметки закупки</span>
              <span class="mt-0.5 block text-sm muted">«Не приехал», «Брак», «Пересорт» — на странице заказа, в чате и в уведомлениях.
                Если выключено, клиент видит позицию «в заказе», пока менеджер не предложит замену или не уберёт её. В каталоге отметки не показываются никогда.</span>
            </span>
            <button role="switch" :aria-checked="ordering.show_item_marks" :disabled="!ordering.can_edit_shop || busy === 'ordering'"
              class="relative mt-1 h-7 w-12 shrink-0 rounded-full transition disabled:opacity-50"
              :class="ordering.show_item_marks ? 'bg-wine-700' : 'bg-stone-300 dark:bg-stone-700'" @click="saveMarks(!ordering.show_item_marks)">
              <span class="absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition-all" :class="ordering.show_item_marks ? 'left-[22px]' : 'left-0.5'" />
            </button>
          </section>
          <template v-if="clientRules">
            <ClientRules :model-value="clientRules.shop" title="Правка заказа клиентом — для всех"
              hint="Что клиент может сделать со своим заказом сам, без чата."
              :disabled="!clientRules.can_edit_shop" :busy="busy === 'ordering'" @save="saveRules('shop', $event)" />
            <ClientRules v-if="clientRules.mine" :model-value="clientRules.mine" title="Правка заказа — мои клиенты"
              hint="Ваши правила для ваших клиентов — поверх общих." :custom="!!clientRules.mine_set && Object.keys(clientRules.mine_set).length > 0"
              :busy="busy === 'ordering'" @save="saveRules('mine', $event)" @reset="saveRules('mine', {}, true)" />
          </template>
          <p v-if="msg.ordering.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.ordering.err }}</p>
          <p v-if="msg.ordering.ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.ordering.ok }}</p>
        </div>

        <!-- ===== Оповещения: кому приходят заказы ===== -->
        <div v-if="tab === 'telegram'" class="grid gap-4">
          <section class="card p-5">
            <p class="font-semibold">Сотрудники</p>
            <p class="text-sm muted">Получают заказы автоматически, если подключили Telegram в профиле</p>
            <div class="mt-3 flex flex-wrap gap-2">
              <span v-for="s in tgReceivers" :key="s.id" class="inline-flex h-8 items-center gap-2 rounded-full bg-wine-50 pl-1 pr-3 text-sm dark:bg-night-line">
                <span class="grid h-6 w-6 place-items-center rounded-full bg-wine-700 text-[10px] font-semibold text-white">{{ initials(s) }}</span>{{ s.name || s.email }}
              </span>
              <span v-if="!tgReceivers.length" class="text-sm muted">Пока никто</span>
            </div>
          </section>
          <section class="card p-5">
            <p class="font-semibold">Дополнительные получатели</p>
            <p class="text-sm muted">Например, общая группа: добавьте в неё {{ tgInfo?.staff_bot ? 'бота сотрудников' : 'бота' }}<template v-if="tgInfo?.username"> @{{ tgInfo.username }}</template>. ID группы начинается с «-100».</p>
            <ul v-if="recips.length" class="mt-4 space-y-2">
              <li v-for="(r, i) in recips" :key="i" class="flex gap-2">
                <input v-model="r.chat_id" class="input h-10 w-40 font-mono text-sm sm:w-44" inputmode="numeric" placeholder="Telegram ID" />
                <input v-model="r.name" class="input h-10 min-w-0 flex-1 text-sm" placeholder="Кто это" maxlength="100" />
                <button class="grid h-10 w-10 shrink-0 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Удалить" @click="recips.splice(i, 1)"><Icon name="trash" :size="16" /></button>
              </li>
            </ul>
            <button class="mt-3 inline-flex items-center gap-1.5 text-sm font-medium text-wine-700 dark:text-wine-300" @click="recips.push({ chat_id: '', name: '' })"><Icon name="plus" :size="16" />Добавить получателя</button>
            <div class="mt-5 flex flex-wrap gap-2 border-t border-wine-50 pt-4 dark:border-night-line">
              <button class="btn-primary h-10 text-sm" :disabled="busy === 'recips'" @click="saveRecips">Сохранить</button>
              <button class="btn-ghost h-10 text-sm" :disabled="busy === 'recips' || !tgInfo?.configured" @click="sendTest">Отправить тест</button>
            </div>
            <p v-if="msg.recips.err" class="mt-3 text-sm font-medium text-red-700 dark:text-red-300">{{ msg.recips.err }}</p>
            <p v-if="msg.recips.ok" class="mt-3 text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.recips.ok }}</p>
            <ul v-if="testResults.length" class="mt-2 space-y-1 text-sm">
              <li v-for="t in testResults" :key="t.chat_id" :class="t.ok ? 'text-emerald-700 dark:text-emerald-400' : 'text-red-700 dark:text-red-300'">{{ t.chat_id }}: {{ t.ok ? 'доставлено' : t.error }}</li>
            </ul>
          </section>
        </div>

        <!-- ===== Сотрудники ===== -->
        <div v-if="tab === 'staff'" class="grid gap-4">
          <section v-if="canAdmin" class="card p-5">
            <p class="font-semibold">Пригласить сотрудника</p>
            <p class="text-sm muted">Одноразовая ссылка — человек входит любым способом и сразу получает доступ</p>
            <div class="mt-4 flex flex-wrap gap-2">
              <select v-model="inviteRole" class="input h-11 min-w-0 flex-1 py-0 text-sm sm:w-auto sm:flex-none">
                <option value="manager">Менеджер</option><option value="admin">Старший менеджер</option><option value="purchasing">Закупка</option><option value="storekeeper">Кладовщик</option><option v-if="me?.role === 'owner' || isDev" value="owner">Владелец</option><option v-if="isDev" value="developer">Разработчик</option>
              </select>
              <button class="btn-primary h-11 text-sm" :disabled="busy === 'staff'" @click="makeInvite">Создать ссылку</button>
            </div>
            <div v-if="invite" class="mt-4 rounded-2xl border border-wine-100 p-3 dark:border-night-line">
              <div class="flex items-center gap-2">
                <code class="min-w-0 flex-1 truncate text-xs">{{ invite.url }}</code>
                <button class="btn-ghost h-9 shrink-0 px-3 text-xs" @click="copyInvite"><Icon :name="copied ? 'check' : 'clip'" :size="14" />{{ copied ? 'Скопировано' : 'Копировать' }}</button>
              </div>
              <p class="mt-1 text-xs muted">{{ invite.role_label }} · {{ invite.days }} дн. или до первого входа</p>
            </div>
          </section>

          <section class="card">
            <div class="flex items-baseline justify-between px-6 pb-2 pt-5">
              <p class="font-semibold">Команда</p>
              <p class="text-sm muted">{{ staff.filter((s) => s.is_active).length }} активных</p>
            </div>
            <p v-if="msg.staff.err" class="px-6 text-sm font-medium text-red-700 dark:text-red-300">{{ msg.staff.err }}</p>
            <p v-if="msg.staff.ok" class="px-6 text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.staff.ok }}</p>
            <ul class="divide-y divide-wine-50 dark:divide-night-line">
              <li v-for="s in staff" :key="s.id" class="flex flex-wrap items-center gap-3 px-6 py-3.5" :class="s.is_active ? '' : 'opacity-50'">
                <span class="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-wine-50 text-sm font-semibold text-wine-700 dark:bg-night-line dark:text-wine-200">{{ initials(s) }}</span>
                <div class="min-w-0 flex-1">
                  <p class="truncate font-medium">
                    <RouterLink v-if="s.customer_id" :to="`/admin/customers/${s.customer_id}`" class="hover:text-wine-700 dark:hover:text-wine-300">{{ s.account || s.name }}</RouterLink>
                    <template v-else>{{ s.name || s.email }}</template>
                    <span v-if="s.id === me?.id" class="ml-1 rounded-full bg-wine-50 px-2 py-0.5 text-[11px] font-medium text-wine-700 dark:bg-night-line dark:text-wine-200">вы</span>
                  </p>
                  <p class="truncate text-xs muted">
                    <template v-if="!(canAdmin && s.id !== me?.id && canTouch(s.role))">{{ s.role_label }} · </template>{{ s.last_login_at ? 'был ' + dateTime(s.last_login_at) : 'ещё не входил' }}<template v-if="s.telegram_id"> · Telegram</template>
                  </p>
                </div>
                <div v-if="canAdmin && s.id !== me?.id && canTouch(s.role)" class="flex w-full items-center gap-1 pl-[52px] sm:w-auto sm:pl-0">
                  <select :value="s.role" class="input h-9 min-w-0 flex-1 py-0 pr-8 text-sm sm:w-auto sm:flex-none" :disabled="!s.is_active" @change="setRole(s, ($event.target as HTMLSelectElement).value)">
                    <option value="manager">Менеджер</option><option value="admin">Старший менеджер</option><option value="purchasing">Закупка</option><option value="storekeeper">Кладовщик</option><option v-if="me?.role === 'owner' || isDev" value="owner">Владелец</option><option v-if="isDev" value="developer">Разработчик</option>
                  </select>
                  <button class="grid h-9 w-9 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" :title="s.is_active ? 'Отключить доступ' : 'Вернуть доступ'" :aria-label="s.is_active ? 'Отключить доступ' : 'Вернуть доступ'" @click="toggleStaff(s)">
                    <Icon :name="s.is_active ? 'x' : 'refresh'" :size="16" />
                  </button>
                </div>
              </li>
            </ul>
          </section>
        </div>

        <!-- ===== Подключения (разработчик): боты, почта ===== -->
        <div v-if="tab === 'dev' && integ" class="grid gap-4">
          <p class="px-1 text-[11px] font-semibold uppercase tracking-wider muted">Telegram</p>
          <BotCard :ref="(el) => (cards.client = el as InstanceType<typeof BotCard> | null)" title="Бот для клиентов" tone="sky" :bot="integ.telegram"
            hint="Каталог, заказы, вопросы менеджеру, рассылки."
            :can-edit="canAdmin" :can-store="integ.can_store_tokens" :busy="busy === 'telegram'"
            @save="saveBot('client', $event)" @remove="removeBot('client')" @reconnect="reconnect('client')" />
          <BotCard :ref="(el) => (cards.staff = el as InstanceType<typeof BotCard> | null)" title="Бот для сотрудников" tone="wine" :bot="integ.telegram_staff"
            hint="Новые заказы, вопросы клиентов, вход в админку. Без него всё идёт через клиентского бота."
            :can-edit="canAdmin" :can-store="integ.can_store_tokens" :busy="busy === 'telegram'"
            @save="saveBot('staff', $event)" @remove="removeBot('staff')" @reconnect="reconnect('staff')" />
          <p v-if="msg.telegram.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.telegram.err }}</p>
          <p v-if="msg.telegram.ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.telegram.ok }}</p>
          <details class="card group p-5 text-sm">
            <summary class="flex cursor-pointer list-none items-center justify-between font-semibold">Настройка в @BotFather<Icon name="chevron" :size="16" class="muted transition group-open:rotate-90" /></summary>
            <ol class="mt-3 list-decimal space-y-1.5 pl-5">
              <li>Бот сотрудников: <code>/newbot</code> → скопируйте токен в карточку выше</li>
              <li>Вход на сайте через Telegram: <code>/setdomain</code> → клиентский бот → <code>{{ siteHost }}</code></li>
              <li>Поиск в чатах «@бот запрос»: <code>/setinline</code> → клиентский бот</li>
              <li>Общая группа: добавьте в неё бота сотрудников, ID — в «Оповещения»</li>
            </ol>
          </details>

          <p class="mt-4 px-1 text-[11px] font-semibold uppercase tracking-wider muted">Уведомления в приложении</p>
          <section class="card p-5 text-sm">
            <div class="flex items-start gap-3">
              <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl" :class="integ.fcm.configured ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : 'bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100'"><Icon name="bell" :size="20" /></span>
              <div class="min-w-0 flex-1">
                <p class="font-semibold">Android · Firebase</p>
                <p v-if="integ.fcm.configured" class="mt-0.5 break-all muted">Проект {{ integ.fcm.project_id }} · {{ integ.fcm.client_email }}</p>
                <p v-else class="mt-0.5 muted">Не подключено. Push в приложение (заказы, сообщения) приходят через Firebase Cloud Messaging.</p>
              </div>
            </div>
            <div class="mt-4 flex flex-wrap gap-2">
              <button class="btn-primary h-10 px-4" :disabled="busy === 'fcm' || !integ.can_store_tokens" @click="fcmFile?.click()">{{ integ.fcm.configured ? 'Заменить ключ' : 'Загрузить ключ (.json)' }}</button>
              <button v-if="integ.fcm.configured" class="btn-ghost h-10 px-4" :disabled="busy === 'fcm'" @click="removeFcm">Отключить</button>
              <input ref="fcmFile" type="file" accept="application/json,.json" class="hidden" @change="uploadFcm" />
            </div>
            <p v-if="msg.fcm.err" class="mt-3 font-medium text-red-700 dark:text-red-300">{{ msg.fcm.err }}</p>
            <p v-if="msg.fcm.ok" class="mt-3 font-medium text-emerald-700 dark:text-emerald-400">{{ msg.fcm.ok }}</p>
            <details class="group mt-3">
              <summary class="flex cursor-pointer list-none items-center justify-between font-semibold">Где взять ключ<Icon name="chevron" :size="16" class="muted transition group-open:rotate-90" /></summary>
              <ol class="mt-2 list-decimal space-y-1.5 pl-5">
                <li>console.firebase.google.com → проект → Настройки проекта (шестерёнка)</li>
                <li>«Сервисные аккаунты» → «Создать закрытый ключ» → скачается файл .json</li>
                <li>Загрузите его кнопкой выше. Ключ хранится зашифрованным и обратно не показывается</li>
              </ol>
            </details>
          </section>
          <p class="mt-4 px-1 text-[11px] font-semibold uppercase tracking-wider muted">Почта</p>
          <SmtpForm @changed="loadInteg().catch(() => {})" />
          <details v-if="integ.smtp.dns && integ.smtp.builtin && !integ.smtp.relay" class="card group p-5 text-sm">
            <summary class="flex cursor-pointer list-none items-center justify-between font-semibold">DNS-записи для встроенного сервера<Icon name="chevron" :size="16" class="muted transition group-open:rotate-90" /></summary>
            <p class="mt-2 muted">Добавьте TXT-записи у регистратора домена</p>
            <div v-for="r in [{ n: integ.smtp.dns.domain, v: integ.smtp.dns.spf }, { n: integ.smtp.dns.dkim_name, v: integ.smtp.dns.dkim }, { n: integ.smtp.dns.dmarc_name, v: integ.smtp.dns.dmarc }].filter((x) => x.v)" :key="r.n" class="mt-3">
              <p class="text-xs font-semibold">TXT · {{ r.n }}</p>
              <div class="mt-1 flex gap-2"><code class="block flex-1 break-all rounded-xl bg-wine-50/60 p-2 text-xs dark:bg-night-line">{{ r.v }}</code>
                <button class="btn-ghost h-9 px-3 text-xs" @click="copy(r.v!)">Копировать</button></div>
            </div>
          </details>
        </div>

        <!-- ===== Доступ клиентов (разработчик) ===== -->
        <div v-if="tab === 'access' && accessCfg" class="grid gap-4">
          <section class="card divide-y divide-wine-50 dark:divide-night-line">
            <label class="flex cursor-pointer items-center gap-4 p-5">
              <span class="min-w-0 flex-1">
                <span class="block font-medium">Подтверждение почты</span>
                <span class="block text-sm muted">Вход по почте — после перехода по ссылке из письма</span>
                <button v-if="!accessCfg.email_ready" type="button" class="mt-1 text-xs font-medium text-amber-700 dark:text-amber-300" @click.prevent="open('dev')">Сначала настройте почту →</button>
              </span>
              <input type="checkbox" class="toggle" :checked="accessCfg.email_verify" :disabled="busy === 'access' || (!accessCfg.email_ready && !accessCfg.email_verify)"
                @change="setAccess({ email_verify: ($event.target as HTMLInputElement).checked })" />
            </label>
            <label class="flex cursor-pointer items-center gap-4 p-5">
              <span class="min-w-0 flex-1">
                <span class="block font-medium">Одобрение регистраций</span>
                <span class="block text-sm muted">До одобрения клиент видит каталог без цен. Одобряют сотрудники с этим правом.</span>
              </span>
              <input type="checkbox" class="toggle" :checked="accessCfg.approval" :disabled="busy === 'access'"
                @change="setAccess({ approval: ($event.target as HTMLInputElement).checked })" />
            </label>
            <label v-if="accessCfg.approval" class="flex cursor-pointer items-center gap-4 p-5">
              <span class="min-w-0 flex-1">
                <span class="block font-medium">Письмо клиенту об одобрении</span>
                <span class="block text-sm muted">В дополнение к сообщению в Telegram</span>
              </span>
              <input type="checkbox" class="toggle" :checked="accessCfg.notify_email" :disabled="busy === 'access'"
                @change="setAccess({ notify_email: ($event.target as HTMLInputElement).checked })" />
            </label>
          </section>
          <p v-if="msg.access.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.access.err }}</p>
          <p v-if="msg.access.ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.access.ok }}</p>
        </div>
      </div>
    </div>
  </div>
</template>
