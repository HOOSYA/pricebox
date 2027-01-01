<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useInfo } from '@/stores/info'
import { useRoute, useRouter } from 'vue-router'
import { adminApi, downloadAdmin, salesStaff, team as loadTeam, type OrderList, type Team } from '@/api/admin'
import { ORDER_STATUS, type OrderStatus } from '@/api/types'
import { dateTime, money } from '@/api/format'
import Icon from '@/components/Icon.vue'
import { deliveryIcon, deliveryPlace } from '@/composables/delivery'
import { callTo, telHref } from '@/composables/telegram'
import { useLive } from '@/composables/live'
import OrdersBoard from '@/components/admin/OrdersBoard.vue'

const info = useInfo()
const route = useRoute()
const router = useRouter()
const WORK: OrderStatus[] = ['accepted', 'processing', 'awaiting', 'assembled']
const TABS: { key: string; label: string; statuses: OrderStatus[] }[] = [
  { key: '', label: 'Все', statuses: [] },
  { key: 'new', label: 'Новые', statuses: ['new'] },
  { key: 'work', label: 'В работе', statuses: WORK },
  { key: 'claim', label: 'Претензии', statuses: [] },
  { key: 'pre', label: 'Предзаказы', statuses: [] },
  ...(['accepted', 'processing', 'awaiting', 'assembled', 'done', 'cancelled'] as OrderStatus[]).map((s) => ({ key: s, label: ORDER_STATUS[s].label, statuses: [s] })),
]
const visibleTabs = computed(() => TABS.filter((t) => (t.key !== 'claim' || f.tab === 'claim' || (data.value?.claims ?? 0) > 0)
  && (t.key !== 'pre' || info.has('preorder') || f.tab === 'pre')))
// Телефон: дата и менеджер — под кнопкой «Фильтры», чтобы список заказов был виден сразу
const showF = ref(false)
// Вид: список или доска по статусам (запоминается на этом устройстве)
const view = ref<'list' | 'board'>((localStorage.getItem('adm_orders_view') as 'list' | 'board') || 'list')
watch(view, (v) => localStorage.setItem('adm_orders_view', v))
const boardTick = ref(0)
const extraFilters = computed(() => [f.date_from, f.date_to, f.who].filter(Boolean).length)

const f = reactive({
  tab: String(route.query.status ?? ''), q: String(route.query.q ?? ''),
  date_from: String(route.query.date_from ?? ''), date_to: String(route.query.date_to ?? ''),
  customer_id: route.query.customer_id ? Number(route.query.customer_id) : undefined as number | undefined,
  who: String(route.query.who ?? ''),  // '' все · mine · none · id менеджера (только старшему)
})
const tm = ref<Team | null>(null)
loadTeam().then((x) => (tm.value = x)).catch(() => {})
const data = ref<OrderList | null>(null)
const items = ref<OrderList['items']>([])
const loading = ref(false)
const error = ref('')
const PAGE = 30

const statuses = computed(() => TABS.find((t) => t.key === f.tab)?.statuses ?? [])
const query = () => ({ status: statuses.value, claim: f.tab === 'claim' || undefined, kind: f.tab === 'pre' ? 'preorder' : undefined, q: f.q.trim() || undefined, date_from: f.date_from || undefined, date_to: f.date_to || undefined, customer_id: f.customer_id,
  mine: f.who === 'mine' || undefined, unassigned: f.who === 'none' || undefined, manager_id: /^\d+$/.test(f.who) ? f.who : undefined })
const tabCount = (t: (typeof TABS)[number]) => {
  const c = data.value?.counts
  if (!c) return null
  if (t.key === 'claim') return data.value?.claims ?? 0
  return t.statuses.length ? t.statuses.reduce((a, s) => a + (c[s] ?? 0), 0) : Object.values(c).reduce((a, n) => a + n, 0)
}

async function load(append = false) {
  loading.value = true; error.value = ''
  try {
    const r = await adminApi<OrderList>('/admin/orders', { query: { ...query(), limit: PAGE, offset: append ? items.value.length : 0 } })
    data.value = r
    items.value = append ? [...items.value, ...r.items] : r.items
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}

let t: number | undefined
watch(() => [f.tab, f.date_from, f.date_to, f.customer_id, f.who], () => { sync(); load() })
watch(() => f.q, () => { clearTimeout(t); t = window.setTimeout(() => { sync(); load() }, 300) })
function sync() {
  router.replace({ query: { status: f.tab || undefined, q: f.q || undefined, date_from: f.date_from || undefined, date_to: f.date_to || undefined, customer_id: f.customer_id, who: f.who || undefined } })
}
let poll: number | undefined
onMounted(() => { load(); poll = window.setInterval(() => { if (!document.hidden && items.value.length <= PAGE) load() }, 60_000) })
onUnmounted(() => clearInterval(poll))
// Новые заказы, статусы и сообщения клиентов — сразу, без ожидания минутного опроса
let lt: number | undefined
useLive('/admin/events', true, () => { clearTimeout(lt); lt = window.setTimeout(() => { if (view.value === 'board') boardTick.value++; else if (items.value.length <= PAGE) load() }, 400) })

const exporting = ref(false)
async function exportXlsx() {
  exporting.value = true
  try { await downloadAdmin('/admin/orders-export.xlsx', query(), 'orders.xlsx') } catch (e) { error.value = (e as Error).message } finally { exporting.value = false }
}
function reset() { Object.assign(f, { tab: '', q: '', date_from: '', date_to: '', customer_id: undefined, who: '' }) }
const tgLink = (o: OrderList['items'][number]) => o.telegram?.username ? `https://t.me/${o.telegram.username}` : null
</script>

<template>
  <div class="flex items-end justify-between gap-3">
    <div>
      <h1 class="h-serif text-3xl">Заказы</h1>
      <p v-if="data" class="mt-1 whitespace-nowrap text-sm tabular-nums muted"><span class="max-sm:hidden">Найдено </span>{{ data.total }}<span class="max-sm:hidden"> на</span><span class="sm:hidden"> ·</span> {{ money(data.amount) }}</p>
    </div>
    <div class="ml-auto flex shrink-0 rounded-2xl bg-wine-50 p-1 dark:bg-night-line" role="tablist" aria-label="Вид">
      <button v-for="v in ([['list', 'Список', 'list'], ['board', 'Доска', 'grid']] as const)" :key="v[0]" type="button" role="tab" :aria-selected="view === v[0]"
        class="inline-flex h-8 items-center gap-1.5 rounded-xl px-3 text-sm font-semibold transition" :class="view === v[0] ? 'bg-white text-wine-800 shadow-card dark:bg-night-card dark:text-wine-50' : 'muted'"
        @click="view = v[0]"><Icon :name="v[2]" :size="16" />{{ v[1] }}</button>
    </div>
    <button class="btn-ghost h-10 w-10 p-0 text-sm sm:w-auto sm:px-5" :disabled="exporting" aria-label="Выгрузить в XLSX" @click="exportXlsx"><Icon name="download" :size="18" /><span class="hidden sm:inline">{{ exporting ? 'Готовим…' : 'Выгрузить в XLSX' }}</span></button>
  </div>

  <div v-if="view === 'list'" class="no-scrollbar -mx-4 mt-5 flex gap-2 overflow-x-auto px-4 sm:mx-0 sm:flex-wrap sm:px-0">
    <button v-for="tb in visibleTabs" :key="tb.key" class="chip h-9" :class="[f.tab === tb.key ? 'chip-active' : '', tb.key === 'claim' && f.tab !== 'claim' ? '!border-amber-300 !bg-amber-50 !text-amber-900 dark:!border-amber-800 dark:!bg-amber-900/30 dark:!text-amber-100' : '']" @click="f.tab = tb.key">
      {{ tb.label }}<span v-if="tabCount(tb) !== null" class="tabular-nums opacity-70">{{ tabCount(tb) }}</span>
    </button>
  </div>

  <div class="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_auto_auto_auto_auto]">
    <div class="flex gap-2 sm:contents">
      <label class="relative min-w-0 flex-1">
        <Icon name="search" :size="18" class="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 muted" />
        <input v-model="f.q" type="search" enterkeyhint="search" class="input h-11 pl-11" placeholder="№, имя, телефон, товар" />
      </label>
      <button type="button" class="relative grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-white text-wine-800 shadow-card dark:bg-night-card dark:text-wine-100 sm:hidden"
        :aria-expanded="showF" aria-label="Фильтры" @click="showF = !showF">
        <Icon name="filter" :size="20" />
        <span v-if="extraFilters" class="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-wine-700 px-1 text-[10px] font-bold text-white">{{ extraFilters }}</span>
      </button>
    </div>
    <!-- Период: подписи «с/по» прямо в поле; на телефоне — под кнопкой «Фильтры» -->
    <div class="min-w-0 grid-cols-2 gap-2 sm:contents" :class="showF ? 'grid' : 'hidden'">
      <label class="date-field sm:w-44"><span>с</span><input v-model="f.date_from" type="date" aria-label="С даты" /></label>
      <label class="date-field sm:w-44"><span>по</span><input v-model="f.date_to" type="date" aria-label="По дату" /></label>
    </div>
    <select v-if="tm?.me.senior" v-model="f.who" class="input h-11 sm:block sm:w-48" :class="showF ? 'block' : 'hidden'" aria-label="Менеджер">
      <option value="">Все менеджеры</option><option value="mine">Мои</option><option value="none">Без менеджера</option>
      <option v-for="m in salesStaff(tm)" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
    </select>
    <button v-if="f.tab || f.q || f.date_from || f.date_to || f.customer_id || f.who" class="btn-ghost h-11 text-sm" @click="reset">Сбросить</button>
  </div>
  <p v-if="f.customer_id" class="mt-2 text-sm muted">Заказы клиента #{{ f.customer_id }}</p>

  <OrdersBoard v-if="view === 'board'" :query="{ ...query() }" :tick="boardTick" :senior="!!tm?.me.senior" />
  <template v-else>
  <p v-if="error" class="card mt-4 p-4 text-sm">{{ error }}</p>

  <!-- Таблица (планшет/десктоп) -->
  <div class="card mt-4 hidden overflow-hidden md:block">
    <table class="w-full text-sm">
      <thead class="bg-wine-50/60 text-left text-xs uppercase tracking-wide muted dark:bg-night-line/50">
        <tr><th class="px-4 py-3">№</th><th class="px-4 py-3">Дата</th><th class="px-4 py-3">Клиент</th><th class="px-4 py-3">Телефон</th><th class="px-4 py-3 text-right">Поз.</th><th class="px-4 py-3 text-right">Сумма</th><th class="px-4 py-3">Статус</th></tr>
      </thead>
      <tbody class="divide-y divide-wine-50 dark:divide-night-line">
        <tr v-for="o in items" :key="o.id" class="cursor-pointer transition hover:bg-wine-50/50 dark:hover:bg-night-line/40" @click="router.push(`/admin/orders/${o.id}`)">
          <td class="px-4 py-3 font-semibold tabular-nums">{{ o.number }}</td>
          <td class="whitespace-nowrap px-4 py-3 muted">{{ dateTime(o.created_at) }}</td>
          <td class="px-4 py-3">
            <p class="font-medium">{{ o.contact.name }}<span v-if="o.kind === 'preorder'" class="ml-1 rounded-full bg-sky-100 px-1.5 py-0.5 text-[10px] font-bold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">предзаказ</span><span v-if="o.unread" class="ml-1 rounded-full bg-wine-700 px-1.5 py-0.5 text-[10px] font-bold text-white">💬 {{ o.unread }}</span><span v-if="o.problems" class="ml-1 rounded-full bg-red-100 px-1.5 py-0.5 text-[10px] font-bold text-red-700 dark:bg-red-900/40 dark:text-red-200">⚠ {{ o.problems }}</span><span v-if="o.decisions" class="ml-1 rounded-full bg-violet-100 px-1.5 py-0.5 text-[10px] font-bold text-violet-800 dark:bg-violet-900/40 dark:text-violet-200">ждём клиента</span><span v-if="o.has_request" class="ml-1 whitespace-nowrap rounded-full bg-orange-500 px-1.5 py-0.5 text-[10px] font-bold text-white">Запрос клиента</span><span v-if="o.claim_status === 'open'" class="ml-1 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-900 dark:bg-amber-900/40 dark:text-amber-100">претензия</span><span v-if="o.rating" class="ml-1 whitespace-nowrap text-[11px] font-semibold" :class="o.rating <= 3 ? 'text-red-600 dark:text-red-300' : 'text-amber-600 dark:text-amber-300'">★ {{ o.rating }}</span></p>
            <p class="text-xs muted">{{ o.contact.company }}<template v-if="o.telegram?.username"> · @{{ o.telegram.username }}</template></p>
            <p v-if="tm?.me.senior" class="text-[11px]" :class="o.manager ? 'text-sky-700 dark:text-sky-300' : 'text-amber-700 dark:text-amber-300'">{{ o.manager ? '👤 ' + o.manager : 'без менеджера' }}</p>
            <p v-if="o.delivery" class="mt-0.5 line-clamp-1 max-w-xs text-xs"><Icon :name="deliveryIcon(o.delivery.type)" :size="13" class="-mt-0.5 mr-1 inline muted" />{{ o.delivery.type_label }}<span v-if="deliveryPlace(o.delivery)" class="muted"> · {{ deliveryPlace(o.delivery) }}</span></p>
            <p v-if="o.comment" class="mt-0.5 line-clamp-1 max-w-xs text-xs italic muted">«{{ o.comment }}»</p>
          </td>
          <td class="whitespace-nowrap px-4 py-3 tabular-nums" @click.stop>
            <a v-if="o.contact.phone" :href="telHref(o.contact.phone)" @click="callTo($event, o.contact.phone)" class="hover:underline">{{ o.contact.phone }}</a>
          </td>
          <td class="px-4 py-3 text-right tabular-nums">{{ o.positions }}</td>
          <td class="whitespace-nowrap px-4 py-3 text-right font-semibold tabular-nums">{{ money(o.total) }}</td>
          <td class="px-4 py-3"><span class="whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>

  <!-- Карточки (телефон) -->
  <ul class="mt-4 space-y-2 md:hidden">
    <li v-for="o in items" :key="o.id" class="card relative p-4">
      <RouterLink :to="`/admin/orders/${o.id}`" class="block">
        <div class="flex items-center justify-between gap-2">
          <p class="font-semibold">№{{ o.number }} <span class="text-sm font-normal muted">· {{ dateTime(o.created_at) }}</span></p>
          <span class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
        </div>
        <p class="mt-1 text-sm">{{ o.contact.name }}<span v-if="o.contact.company" class="muted"> · {{ o.contact.company }}</span><span v-if="o.kind === 'preorder'" class="ml-1 rounded-full bg-sky-100 px-1.5 py-0.5 text-[10px] font-bold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">предзаказ</span><span v-if="o.unread" class="ml-1 rounded-full bg-wine-700 px-1.5 py-0.5 text-[10px] font-bold text-white">💬 {{ o.unread }}</span><span v-if="o.problems" class="ml-1 rounded-full bg-red-100 px-1.5 py-0.5 text-[10px] font-bold text-red-700 dark:bg-red-900/40 dark:text-red-200">⚠ {{ o.problems }}</span><span v-if="o.decisions" class="ml-1 rounded-full bg-violet-100 px-1.5 py-0.5 text-[10px] font-bold text-violet-800 dark:bg-violet-900/40 dark:text-violet-200">ждём клиента</span><span v-if="o.has_request" class="ml-1 whitespace-nowrap rounded-full bg-orange-500 px-1.5 py-0.5 text-[10px] font-bold text-white">Запрос клиента</span><span v-if="o.claim_status === 'open'" class="ml-1 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-900 dark:bg-amber-900/40 dark:text-amber-100">претензия</span><span v-if="o.rating" class="ml-1 whitespace-nowrap text-[11px] font-semibold" :class="o.rating <= 3 ? 'text-red-600 dark:text-red-300' : 'text-amber-600 dark:text-amber-300'">★ {{ o.rating }}</span></p>
        <p v-if="o.delivery" class="mt-1 flex items-start gap-1.5 text-xs"><Icon :name="deliveryIcon(o.delivery.type)" :size="14" class="mt-px shrink-0 muted" /><span class="line-clamp-1">{{ o.delivery.type_label }}<span v-if="deliveryPlace(o.delivery)" class="muted"> · {{ deliveryPlace(o.delivery) }}</span></span></p>
        <!-- сумма, позиции и менеджер — одной строкой; справа место под кнопки связи -->
        <p class="mt-1.5 pr-24 text-sm tabular-nums"><b>{{ money(o.total) }}</b> <span class="muted">· {{ o.positions }} поз.</span>
          <span v-if="tm?.me.senior" class="text-xs" :class="o.manager ? 'text-sky-700 dark:text-sky-300' : 'text-amber-700 dark:text-amber-300'"> · {{ o.manager || 'без менеджера' }}</span></p>
      </RouterLink>
      <div class="absolute bottom-3 right-3 flex gap-1.5">
        <a v-if="tgLink(o)" :href="tgLink(o)!" target="_blank" rel="noopener" class="grid h-10 w-10 place-items-center rounded-full bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100" aria-label="Написать в Telegram"><Icon name="send" :size="17" /></a>
        <a v-if="o.contact.phone" :href="telHref(o.contact.phone)" @click="callTo($event, o.contact.phone)" class="grid h-10 w-10 place-items-center rounded-full bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100" :aria-label="`Позвонить ${o.contact.name}`"><Icon name="phone" :size="17" /></a>
      </div>
    </li>
  </ul>

  <div v-if="!loading && !items.length && !error" class="card mt-4 px-6 py-14 text-center">
    <Icon name="list" :size="40" class="mx-auto text-wine-300" />
    <p class="mt-3 font-semibold">Заказов не найдено</p>
    <p class="mt-1 text-sm muted">Когда клиент оформит заказ, он появится здесь, а менеджеру придёт уведомление в Telegram.</p>
  </div>
  <button v-if="data && items.length < data.total" class="btn-ghost mx-auto mt-4 flex" :disabled="loading" @click="load(true)">Показать ещё</button>
  </template>
</template>
