<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { adminApi, can, staffMe, type StaffMe, STATUS_LABEL, type AdminOrder, type LostCustomer, type PriceStats, type PriceVersion } from '@/api/admin'
import { ORDER_STATUS } from '@/api/types'
import { dateTime, money, plural } from '@/api/format'
import Icon from '@/components/Icon.vue'
import ManagerRatings from '@/components/admin/ManagerRatings.vue'
import { useInfo } from '@/stores/info'
import { useLive } from '@/composables/live'

const info = useInfo()

interface Dash {
  today: { orders: number; amount: number }
  orders: { new: number; in_progress: number; done: number; cancelled: number }
  customers: { total: number; new_7d: number }
  products_active: number
  price: { id: number; published_at: string; file_name: string; stats: PriceStats } | null
  last_import: { id: number; status: PriceVersion['status']; uploaded_at: string; file_name: string; stats: PriceStats; error: string | null } | null
  daily: { date: string; orders: number; amount: number }[]
  recent: AdminOrder[]
  senior: Senior | null
  lost?: LostCustomer[]
  preorder?: { open: boolean; closes_at: string | null; next_open: string | null; orders: number } | null
  todo?: Todo | null
}
interface TodoOrder { id: number; number: number; name: string; total: number; at: string }
interface Todo {
  picked?: { n: number; items: TodoOrder[] }
  wh_marks?: { n: number; items: (TodoOrder & { marks: number })[] }
  new: { n: number; items: TodoOrder[] }
  claims: { n: number; items: TodoOrder[] }
  chats: { n: number; items: { id: number; name: string; since: string; n: number; text: string }[] }
  pending: number
  unassigned: number
}
interface Period { orders: number; amount: number; avg: number; cancelled: number; new_customers: number; buyers: number }
interface Senior {
  cur: Period; prev: Period
  team: { id: number | null; name: string; orders: number; amount: number; avg: number; rating: number | null; clients: number }[]
  top: { title: string; qty: number; amount: number }[]
}
const d = ref<Dash | null>(null)
const me = ref<StaffMe | null>(null)
staffMe().then((m) => (me.value = m)).catch(() => {})
// Показатели и аналитика: на телефоне свёрнуты (главное — «Нужно сделать»), на компьютере открыты; выбор запоминается
const STATS_KEY = 'dash-stats-open'
const saved = (() => { try { return localStorage.getItem(STATS_KEY) } catch { return null } })()
const statsOpen = ref(saved ? saved === '1' : matchMedia('(min-width: 1024px)').matches)
function onToggle(e: Event) {
  statsOpen.value = (e.target as HTMLDetailsElement).open
  try { localStorage.setItem(STATS_KEY, statsOpen.value ? '1' : '0') } catch { /* приватный режим */ }
}
const error = ref('')
async function load() { try { d.value = await adminApi<Dash>('/admin/dashboard'); error.value = '' } catch (e) { if (!d.value) error.value = (e as Error).message } }
onMounted(load)
// Новый заказ, сообщение, смена статуса — сводка обновляется сама (не чаще раза в 1.5 с)
let lt = 0
useLive('/admin/events', true, () => { clearTimeout(lt); lt = window.setTimeout(load, 1500) })
// «ждёт 12 мин»: пересчитывается раз в минуту
const now = ref(Date.now())
let tick = 0
onMounted(() => { tick = window.setInterval(() => (now.value = Date.now()), 60_000) })
onUnmounted(() => { clearInterval(tick); clearTimeout(lt) })
function ago(iso: string) {
  const m = Math.max(0, Math.round((now.value - new Date(iso).getTime()) / 60_000))
  if (m < 1) return 'только что'
  if (m < 60) return `${m} мин`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h} ч${m % 60 && h < 3 ? ` ${m % 60} мин` : ''}`
  return `${Math.floor(h / 24)} дн`
}
const late = (iso: string, min: number) => now.value - new Date(iso).getTime() > min * 60_000
const todoCount = computed(() => {
  const t = d.value?.todo
  return t ? t.new.n + t.claims.n + t.chats.n + t.pending + t.unassigned + (t.picked?.n ?? 0) + (t.wh_marks?.n ?? 0) : 0
})

const preWhen = (iso: string | null) => iso ? new Date(iso).toLocaleString('ru-RU', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''
const draft = computed(() => d.value?.last_import && ['review', 'mapping', 'parsing'].includes(d.value.last_import.status) ? d.value.last_import : null)
const maxDay = computed(() => Math.max(1, ...(d.value?.daily.map((x) => x.amount) ?? [1])))
const weekday = (iso: string) => new Date(iso + 'T00:00').toLocaleDateString('ru-RU', { weekday: 'short' })
const dayNum = (iso: string) => new Date(iso + 'T00:00').getDate()
const sum14 = computed(() => d.value?.daily.reduce((a, x) => a + x.amount, 0) ?? 0)
// изменение к предыдущим 30 дням, %
function delta(k: keyof Period) {
  const s = d.value?.senior
  if (!s || !s.prev[k]) return null
  return Math.round(((s.cur[k] - s.prev[k]) / s.prev[k]) * 100)
}
const KPI: { k: keyof Period; l: string; money?: boolean }[] = [
  { k: 'amount', l: 'Выручка', money: true }, { k: 'orders', l: 'Заказов' }, { k: 'avg', l: 'Средний чек', money: true }, { k: 'new_customers', l: 'Новых клиентов' },
]
const cnt14 = computed(() => d.value?.daily.reduce((a, x) => a + x.orders, 0) ?? 0)
</script>

<template>
  <h1 class="h-serif text-2xl sm:text-3xl">Панель управления</h1>
  <div v-if="error && !d" class="card mt-6 flex flex-wrap items-center gap-3 p-5 text-sm" role="alert">
    <span class="min-w-0 flex-1">{{ error }}</span>
    <button class="btn-ghost h-10 px-4 text-sm" @click="load">Повторить</button>
  </div>
  <div v-else-if="!d" class="mt-6 grid gap-3" aria-busy="true" aria-label="Загрузка">
    <div class="grid grid-cols-3 gap-2 sm:gap-3"><div v-for="i in 3" :key="i" class="card h-20 animate-pulse" /></div>
    <div class="card h-40 animate-pulse" />
  </div>

  <!-- Коротко о сегодняшнем дне: одна строка вместо шести карточек -->
  <section v-if="d" class="mt-4 grid grid-cols-3 gap-2 sm:gap-3">
    <RouterLink to="/admin/orders" class="card px-3 py-2.5 sm:p-4">
      <p class="text-xs muted">Сегодня</p>
      <p class="text-xl font-bold tabular-nums sm:text-2xl">{{ d.today.orders }}</p>
      <p class="truncate text-[11px] tabular-nums muted">{{ money(d.today.amount) }}</p>
    </RouterLink>
    <RouterLink :to="{ path: '/admin/orders', query: { status: 'new' } }" class="card px-3 py-2.5 sm:p-4" :class="d.orders.new ? 'ring-2 ring-wine-600' : ''">
      <p class="text-xs muted">Новые</p>
      <p class="text-xl font-bold tabular-nums sm:text-2xl" :class="d.orders.new ? 'text-wine-700 dark:text-wine-300' : ''">{{ d.orders.new }}</p>
      <p class="truncate text-[11px] muted">не приняты</p>
    </RouterLink>
    <RouterLink :to="{ path: '/admin/orders', query: { status: 'work' } }" class="card px-3 py-2.5 sm:p-4">
      <p class="text-xs muted">В работе</p>
      <p class="text-xl font-bold tabular-nums sm:text-2xl">{{ d.orders.in_progress }}</p>
      <p class="truncate text-[11px] muted">в процессе</p>
    </RouterLink>
  </section>

  <!-- Нужно сделать: всё, что ждёт менеджера прямо сейчас -->
  <section v-if="d?.todo" class="mt-5">
    <div v-if="!todoCount" class="card flex items-center gap-3 p-4">
      <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-emerald-600 text-white"><Icon name="check" :size="20" /></span>
      <div><p class="font-semibold">Всё сделано</p><p class="text-sm muted">Новых заказов, сообщений и претензий нет</p></div>
    </div>
    <template v-else>
      <p class="px-1 text-sm font-semibold muted">Нужно сделать · {{ todoCount }}</p>
      <div class="mt-2 grid gap-3 lg:grid-cols-2">
        <div v-if="d.todo.new.n" class="card overflow-hidden">
          <RouterLink :to="{ path: '/admin/orders', query: { status: 'new' } }" class="flex items-center gap-3 p-4 pb-2">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-600 text-white"><Icon name="list" :size="20" /></span>
            <p class="min-w-0 flex-1 font-semibold">Новые заказы <span class="tabular-nums">{{ d.todo.new.n }}</span></p>
            <Icon name="chevron" class="shrink-0 muted" />
          </RouterLink>
          <RouterLink v-for="o in d.todo.new.items" :key="o.id" :to="`/admin/orders/${o.id}`" class="todo-row">
            <span class="min-w-0 flex-1 truncate">№{{ o.number }} · {{ o.name }}</span>
            <span class="shrink-0 tabular-nums muted">{{ money(o.total) }}</span>
            <span class="todo-age" :class="late(o.at, 30) ? 'todo-late' : ''">{{ ago(o.at) }}</span>
          </RouterLink>
          <div class="h-2" />
        </div>

        <div v-if="d.todo.chats.n" class="card overflow-hidden">
          <RouterLink :to="{ path: '/admin/chats', query: { filter: 'unread' } }" class="flex items-center gap-3 p-4 pb-2">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-sky-600 text-white"><Icon name="chat" :size="20" /></span>
            <p class="min-w-0 flex-1 font-semibold">Ждут ответа <span class="tabular-nums">{{ d.todo.chats.n }}</span></p>
            <Icon name="chevron" class="shrink-0 muted" />
          </RouterLink>
          <RouterLink v-for="c in d.todo.chats.items" :key="c.id" :to="`/admin/chats/${c.id}`" class="todo-row">
            <span class="min-w-0 flex-1">
              <span class="block truncate">{{ c.name }}<span v-if="c.n > 1" class="muted"> · {{ c.n }}</span></span>
              <span v-if="c.text" class="block truncate text-xs muted">{{ c.text }}</span>
            </span>
            <span class="todo-age" :class="late(c.since, 15) ? 'todo-late' : ''">{{ ago(c.since) }}</span>
          </RouterLink>
          <div class="h-2" />
        </div>

        <div v-if="d.todo.picked?.n" class="card overflow-hidden">
          <div class="flex items-center gap-3 p-4 pb-2">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-emerald-600 text-white"><Icon name="box" :size="20" /></span>
            <p class="min-w-0 flex-1 font-semibold">Собраны — подтвердить <span class="tabular-nums">{{ d.todo.picked.n }}</span></p>
          </div>
          <RouterLink v-for="o in d.todo.picked.items" :key="o.id" :to="`/admin/orders/${o.id}`" class="todo-row">
            <span class="min-w-0 flex-1 truncate">№{{ o.number }} · {{ o.name }}</span>
            <span class="todo-age" :class="late(o.at, 30) ? 'todo-late' : ''">{{ ago(o.at) }}</span>
          </RouterLink>
          <div class="h-2" />
        </div>

        <div v-if="d.todo.wh_marks?.n" class="card overflow-hidden">
          <div class="flex items-center gap-3 p-4 pb-2">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-amber-500 text-white"><Icon name="alert" :size="20" /></span>
            <p class="min-w-0 flex-1 font-semibold">Отметки склада <span class="tabular-nums">{{ d.todo.wh_marks.n }}</span></p>
          </div>
          <RouterLink v-for="o in d.todo.wh_marks.items" :key="o.id" :to="`/admin/orders/${o.id}`" class="todo-row">
            <span class="min-w-0 flex-1 truncate">№{{ o.number }} · {{ o.name }}<span class="muted"> · {{ o.marks }}</span></span>
            <span class="todo-age" :class="late(o.at, 20) ? 'todo-late' : ''">{{ ago(o.at) }}</span>
          </RouterLink>
          <div class="h-2" />
        </div>

        <div v-if="d.todo.claims.n" class="card overflow-hidden">
          <RouterLink :to="{ path: '/admin/orders', query: { status: 'claim' } }" class="flex items-center gap-3 p-4 pb-2">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-amber-500 text-white"><Icon name="alert" :size="20" /></span>
            <p class="min-w-0 flex-1 font-semibold">Претензии <span class="tabular-nums">{{ d.todo.claims.n }}</span></p>
            <Icon name="chevron" class="shrink-0 muted" />
          </RouterLink>
          <RouterLink v-for="o in d.todo.claims.items" :key="o.id" :to="`/admin/orders/${o.id}`" class="todo-row">
            <span class="min-w-0 flex-1 truncate">№{{ o.number }} · {{ o.name }}</span>
            <span class="todo-age" :class="late(o.at, 24 * 60) ? 'todo-late' : ''">{{ ago(o.at) }}</span>
          </RouterLink>
          <div class="h-2" />
        </div>

        <div v-if="d.todo.pending || d.todo.unassigned" class="grid gap-3" :class="d.todo.pending && d.todo.unassigned ? 'grid-cols-2' : ''">
          <RouterLink v-if="d.todo.pending" :to="{ path: '/admin/customers', query: { pending: '1' } }" class="card flex items-center gap-3 p-4">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-100"><Icon name="users" :size="20" /></span>
            <div class="min-w-0 flex-1"><p class="font-semibold">Регистрации <span class="tabular-nums">{{ d.todo.pending }}</span></p><p class="truncate text-xs muted">ждут одобрения</p></div>
          </RouterLink>
          <RouterLink v-if="d.todo.unassigned" :to="{ path: '/admin/orders', query: { who: 'none' } }" class="card flex items-center gap-3 p-4">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="user" :size="20" /></span>
            <div class="min-w-0 flex-1"><p class="font-semibold">Без менеджера <span class="tabular-nums">{{ d.todo.unassigned }}</span></p><p class="truncate text-xs muted">активные заказы</p></div>
          </RouterLink>
        </div>
      </div>
    </template>
  </section>

  <RouterLink v-if="draft && can(me, 'catalog')" :to="`/admin/prices/${draft.id}`" class="card mt-6 flex items-center gap-4 border-l-4 border-wine-600 p-5">
    <Icon name="sparkle" class="text-wine-600" />
    <div class="flex-1"><p class="font-semibold">Загружен новый прайс — ждёт проверки</p><p class="text-sm muted">{{ draft.file_name }} · спорных: {{ draft.stats.pending ?? 0 }}</p></div>
    <Icon name="chevron" />
  </RouterLink>

  <template v-if="d">
    <RouterLink v-if="d.preorder" to="/admin/preorder" class="card mt-6 flex items-center gap-4 p-4 sm:p-5"
      :class="d.preorder.open ? 'ring-1 ring-emerald-300 dark:ring-emerald-800' : ''">
      <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl" :class="d.preorder.open ? 'bg-emerald-600 text-white' : 'bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200'"><Icon name="calendar" :size="20" /></span>
      <div class="min-w-0 flex-1">
        <p class="font-semibold">{{ d.preorder.open ? 'Идёт предзаказ' : 'Предзаказ закрыт' }}<span v-if="d.preorder.open" class="font-normal muted"> · {{ d.preorder.orders }} {{ plural(d.preorder.orders, 'заказ', 'заказа', 'заказов') }}</span></p>
        <p class="truncate text-sm muted">{{ d.preorder.open ? (d.preorder.closes_at ? `до ${preWhen(d.preorder.closes_at)}` : 'открыт вручную') : (d.preorder.next_open ? `откроется ${preWhen(d.preorder.next_open)}` : 'расписание не задано') }}</p>
      </div>
      <Icon name="chevron" class="shrink-0 muted" />
    </RouterLink>

    <section class="mt-6">
      <div class="card p-5">
        <div class="flex items-center justify-between">
          <p class="font-semibold">Заказы в работе</p>
          <RouterLink to="/admin/orders" class="text-sm font-semibold text-wine-700 dark:text-wine-300">Все</RouterLink>
        </div>
        <p v-if="!d.recent.length" class="mt-6 text-center text-sm muted">Открытых заказов нет</p>
        <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="(o, i) in d.recent" :key="o.id" :class="i >= 5 ? 'hidden sm:block' : ''">
            <RouterLink :to="`/admin/orders/${o.id}`" class="flex items-center gap-3 py-2.5">
              <div class="min-w-0 flex-1">
                <p class="truncate text-sm font-semibold">№{{ o.number }} · {{ o.contact.name }}</p>
                <p class="text-xs muted">{{ dateTime(o.created_at) }} · {{ money(o.total) }}</p>
              </div>
              <span class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
            </RouterLink>
          </li>
        </ul>
      </div>
    </section>
  </template>

  <!-- Постоянные клиенты, которые давно не заказывали -->
  <section v-if="d?.lost?.length" class="card mt-6 p-5">
    <div class="flex items-baseline justify-between gap-3">
      <p class="font-semibold">Давно не заказывали</p>
      <RouterLink to="/admin/customers?tab=lost" class="text-sm font-semibold text-wine-700 dark:text-wine-300">Все</RouterLink>
    </div>
    <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="c in d.lost" :key="c.id" class="flex items-center gap-3 py-2.5">
        <RouterLink :to="`/admin/customers/${c.id}`" class="min-w-0 flex-1">
          <p class="truncate text-sm font-medium">{{ c.name || 'Без имени' }}<span v-if="c.company" class="muted"> · {{ c.company }}</span></p>
          <p class="text-xs muted">молчит {{ c.days_since }} дн. · обычно раз в {{ c.usual_days }} дн. · {{ money(c.spent) }}</p>
        </RouterLink>
        <RouterLink :to="`/admin/chats/${c.id}`" class="btn-ghost h-9 shrink-0 px-3 text-sm"><Icon name="chat" :size="16" /><span class="hidden sm:inline">Написать</span></RouterLink>
      </li>
    </ul>
  </section>

  <!-- Показатели: на телефоне свёрнуты, чтобы наверху было только то, что ждёт действия -->
  <details v-if="d" class="group mt-6" :open="statsOpen" @toggle="onToggle">
    <summary class="flex cursor-pointer list-none items-center justify-between rounded-2xl px-1 py-2 font-semibold">
      <span>Показатели и аналитика</span>
      <Icon name="chevron" :size="18" class="muted transition group-open:rotate-90" />
    </summary>
    <div class="mt-1">
      <div class="card p-5">
        <div class="flex items-baseline justify-between">
          <p class="font-semibold">Заявки за 14 дней</p>
          <p class="text-sm tabular-nums muted">{{ cnt14 }} · {{ money(sum14) }}</p>
        </div>
        <div class="mt-4 flex h-40 items-end gap-1.5" role="img" :aria-label="`Заявки за 14 дней: ${cnt14} на ${money(sum14)}`">
          <div v-for="x in d.daily" :key="x.date" class="group flex h-full flex-1 flex-col items-center justify-end gap-1">
            <span class="text-[10px] tabular-nums opacity-0 transition group-hover:opacity-100">{{ x.orders || '' }}</span>
            <div class="w-full max-w-[28px] rounded-t-md bg-wine-600/85 transition group-hover:bg-wine-700 dark:bg-wine-500/80"
              :style="{ height: x.amount ? `${Math.max(4, (x.amount / maxDay) * 100)}%` : '2px' }" :title="`${x.date}: ${x.orders} заказ., ${money(x.amount)}`" />
            <span class="text-[10px] tabular-nums muted">{{ dayNum(x.date) }}</span>
            <span class="hidden text-[9px] uppercase muted sm:block">{{ weekday(x.date) }}</span>
          </div>
        </div>
      </div>


      <section class="mt-3 grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <RouterLink :to="{ path: '/admin/orders', query: { status: 'done' } }" class="card p-4 transition hover:shadow-lift">
          <p class="text-sm muted">Завершённые</p>
          <p class="mt-1 text-2xl font-bold tabular-nums">{{ d.orders.done }}</p>
          <p class="text-xs muted">отменено: {{ d.orders.cancelled }}</p>
        </RouterLink>
        <RouterLink to="/admin/customers" class="card p-4 transition hover:shadow-lift">
          <p class="text-sm muted">Клиентов</p>
          <p class="mt-1 text-2xl font-bold tabular-nums">{{ d.customers.total }}</p>
          <p class="text-xs muted">+{{ d.customers.new_7d }} за 7 дней</p>
        </RouterLink>
        <div class="card p-4">
          <p class="text-sm muted">Активных товаров</p>
          <p class="mt-1 text-2xl font-bold tabular-nums">{{ d.products_active }}</p>
          <p class="text-xs muted">в каталоге сейчас</p>
        </div>
        <RouterLink v-if="can(me, 'catalog')" :to="d.last_import ? `/admin/prices/${d.last_import.id}` : '/admin/prices'" class="card min-w-0 p-4 transition hover:shadow-lift">
          <p class="text-sm muted">Прайс</p>
          <p class="mt-1 truncate font-semibold">{{ d.last_import ? d.last_import.file_name : 'ещё не загружали' }}</p>
          <p v-if="d.last_import" class="truncate text-xs muted">{{ dateTime(d.last_import.uploaded_at) }} · {{ STATUS_LABEL[d.last_import.status] }}</p>
          <p v-if="d.price" class="mt-1 text-xs tabular-nums muted">новых {{ d.price.stats.new ?? 0 }} · цена изм. {{ d.price.stats.price_changed ?? 0 }}</p>
        </RouterLink>
      </section>
  <section v-if="d?.senior" class="mt-6">
    <div class="flex items-baseline justify-between gap-3 px-1">
      <p class="font-semibold">За 30 дней</p>
      <p class="text-xs muted">к предыдущим 30 дням</p>
    </div>
    <div class="mt-2 grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
      <div v-for="x in KPI" :key="x.k" class="card p-5">
        <p class="text-sm muted">{{ x.l }}</p>
        <p class="mt-1 truncate text-2xl font-bold tabular-nums">{{ x.money ? money(d.senior.cur[x.k]) : d.senior.cur[x.k] }}</p>
        <p class="text-xs tabular-nums" :class="delta(x.k) == null ? 'muted' : delta(x.k)! >= 0 ? 'text-emerald-700 dark:text-emerald-400' : 'text-red-700 dark:text-red-300'">
          {{ delta(x.k) == null ? 'раньше не было' : `${delta(x.k)! >= 0 ? '+' : ''}${delta(x.k)}%` }}</p>
      </div>
    </div>
    <div class="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.3fr)_1fr]">
      <div class="card overflow-hidden">
        <p class="px-5 pt-5 font-semibold">Команда</p>
        <div class="overflow-x-auto">
          <table class="mt-2 w-full min-w-[480px] text-sm">
            <thead class="text-left text-xs muted">
              <tr><th class="px-5 py-2 font-medium">Менеджер</th><th class="px-2 py-2 text-right font-medium">Заказов</th>
                <th class="px-2 py-2 text-right font-medium">Сумма</th><th class="px-2 py-2 text-right font-medium">Ср. чек</th>
                <th class="px-2 py-2 text-right font-medium">Оценка</th><th class="px-5 py-2 text-right font-medium">Клиентов</th></tr>
            </thead>
            <tbody class="divide-y divide-wine-50 dark:divide-night-line">
              <tr v-for="m in d.senior.team" :key="m.id ?? 0">
                <td class="truncate px-5 py-2.5 font-medium">{{ m.name }}</td>
                <td class="px-2 py-2.5 text-right tabular-nums">{{ m.orders }}</td>
                <td class="whitespace-nowrap px-2 py-2.5 text-right tabular-nums">{{ money(m.amount) }}</td>
                <td class="whitespace-nowrap px-2 py-2.5 text-right tabular-nums">{{ money(m.avg) }}</td>
                <td class="px-2 py-2.5 text-right tabular-nums">{{ m.rating ? `★ ${m.rating}` : '—' }}</td>
                <td class="px-5 py-2.5 text-right tabular-nums">{{ m.clients }}</td>
              </tr>
              <tr v-if="!d.senior.team.length"><td colspan="6" class="px-5 py-6 text-center muted">Заказов за 30 дней нет</td></tr>
            </tbody>
          </table>
        </div>
        <p class="px-5 pb-4 pt-2 text-xs muted">Отменено: {{ d.senior.cur.cancelled }} · покупали: {{ d.senior.cur.buyers }} клиентов</p>
      </div>
      <div class="card p-5">
        <p class="font-semibold">Чаще всего заказывают</p>
        <ol class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="(t, i) in d.senior.top" :key="t.title" class="flex items-center gap-3 py-2.5 text-sm">
            <span class="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-wine-50 text-xs font-bold text-wine-700 dark:bg-night-line dark:text-wine-200">{{ i + 1 }}</span>
            <span class="min-w-0 flex-1 truncate">{{ t.title }}</span>
            <span class="shrink-0 text-right text-xs tabular-nums muted">{{ t.qty }} уп. · {{ money(t.amount) }}</span>
          </li>
          <li v-if="!d.senior.top.length" class="py-6 text-center text-sm muted">Пока нет данных</li>
        </ol>
      </div>
    </div>
  </section>


      <ManagerRatings v-if="info.has('feedback')" />
      <RouterLink v-if="can(me, 'catalog')" to="/admin/prices" class="btn-primary mt-6 hidden lg:inline-flex"><Icon name="box" :size="18" />Загрузить новый прайс</RouterLink>
    </div>
  </details>
</template>

<style scoped>
.todo-row { @apply flex min-h-[44px] items-center gap-3 px-4 py-2 text-sm transition active:bg-wine-50 dark:active:bg-night-line; }
.todo-age { @apply shrink-0 rounded-full bg-wine-50 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-wine-800 dark:bg-night-line dark:text-wine-200; }
.todo-late { @apply bg-red-600 text-white dark:bg-red-600 dark:text-white; }
</style>
