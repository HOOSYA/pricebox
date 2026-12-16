<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { adminApi, STATUS_LABEL, type AdminOrder, type LostCustomer, type PriceStats, type PriceVersion } from '@/api/admin'
import { ORDER_STATUS } from '@/api/types'
import { dateTime, money, plural } from '@/api/format'
import Icon from '@/components/Icon.vue'
import ManagerRatings from '@/components/admin/ManagerRatings.vue'
import { useInfo } from '@/stores/info'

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
}
interface Period { orders: number; amount: number; avg: number; cancelled: number; new_customers: number; buyers: number }
interface Senior {
  cur: Period; prev: Period
  team: { id: number | null; name: string; orders: number; amount: number; avg: number; rating: number | null; clients: number }[]
  top: { title: string; qty: number; amount: number }[]
}
const d = ref<Dash | null>(null)
const error = ref('')
onMounted(async () => { try { d.value = await adminApi<Dash>('/admin/dashboard') } catch (e) { error.value = (e as Error).message } })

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
  <h1 class="h-serif text-3xl">Панель управления</h1>
  <p v-if="error" class="card mt-6 p-5 text-sm">{{ error }}</p>

  <RouterLink v-if="draft" :to="`/admin/prices/${draft.id}`" class="card mt-6 flex items-center gap-4 border-l-4 border-wine-600 p-5">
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

    <section class="mt-6 grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
      <RouterLink to="/admin/orders" class="card p-5 transition hover:shadow-lift">
        <p class="text-sm muted">Заказов сегодня</p>
        <p class="mt-1 text-3xl font-bold tabular-nums">{{ d.today.orders }}</p>
        <p class="text-xs tabular-nums muted">{{ money(d.today.amount) }}</p>
      </RouterLink>
      <RouterLink :to="{ path: '/admin/orders', query: { status: 'new' } }" class="card p-5 transition hover:shadow-lift" :class="d.orders.new ? 'ring-2 ring-wine-600' : ''">
        <p class="text-sm muted">Новые</p>
        <p class="mt-1 text-3xl font-bold tabular-nums" :class="d.orders.new ? 'text-wine-700 dark:text-wine-300' : ''">{{ d.orders.new }}</p>
        <p class="text-xs muted">ждут менеджера</p>
      </RouterLink>
      <RouterLink :to="{ path: '/admin/orders', query: { status: 'work' } }" class="card p-5 transition hover:shadow-lift">
        <p class="text-sm muted">В обработке</p>
        <p class="mt-1 text-3xl font-bold tabular-nums">{{ d.orders.in_progress }}</p>
        <p class="text-xs muted">принятые, собираются</p>
      </RouterLink>
      <RouterLink :to="{ path: '/admin/orders', query: { status: 'done' } }" class="card p-5 transition hover:shadow-lift">
        <p class="text-sm muted">Завершённые</p>
        <p class="mt-1 text-3xl font-bold tabular-nums">{{ d.orders.done }}</p>
        <p class="text-xs muted">отменено: {{ d.orders.cancelled }}</p>
      </RouterLink>
      <RouterLink to="/admin/customers" class="card p-5 transition hover:shadow-lift">
        <p class="text-sm muted">Клиентов</p>
        <p class="mt-1 text-3xl font-bold tabular-nums">{{ d.customers.total }}</p>
        <p class="text-xs muted">+{{ d.customers.new_7d }} за 7 дней</p>
      </RouterLink>
      <div class="card p-5">
        <p class="text-sm muted">Активных товаров</p>
        <p class="mt-1 text-3xl font-bold tabular-nums">{{ d.products_active }}</p>
        <p class="text-xs muted">в каталоге сейчас</p>
      </div>
      <RouterLink :to="d.last_import ? `/admin/prices/${d.last_import.id}` : '/admin/prices'" class="card col-span-2 p-5 transition hover:shadow-lift">
        <p class="text-sm muted">Последний импорт прайса</p>
        <template v-if="d.last_import">
          <p class="mt-1 truncate font-semibold">{{ d.last_import.file_name }}</p>
          <p class="text-xs muted">{{ dateTime(d.last_import.uploaded_at) }} · {{ STATUS_LABEL[d.last_import.status] }}</p>
          <p v-if="d.price" class="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums">
            <span>обновлено <b>{{ d.price.stats.updated ?? 0 }}</b></span>
            <span>новых <b>{{ d.price.stats.new ?? 0 }}</b></span>
            <span>скрыто <b>{{ d.price.stats.hidden ?? 0 }}</b></span>
            <span>цена изменилась <b>{{ d.price.stats.price_changed ?? 0 }}</b></span>
          </p>
        </template>
        <p v-else class="mt-1 font-semibold">ещё не было</p>
      </RouterLink>
    </section>

    <section class="mt-6 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.3fr)_1fr]">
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

      <div class="card p-5">
        <div class="flex items-center justify-between">
          <p class="font-semibold">Заказы в работе</p>
          <RouterLink to="/admin/orders" class="text-sm font-semibold text-wine-700 dark:text-wine-300">Все</RouterLink>
        </div>
        <p v-if="!d.recent.length" class="mt-6 text-center text-sm muted">Открытых заказов нет</p>
        <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="o in d.recent" :key="o.id">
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

  <ManagerRatings v-if="info.has('feedback')" />

  <section class="mt-6 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
    <RouterLink to="/admin/prices" class="btn-primary"><Icon name="box" :size="18" />Загрузить новый прайс</RouterLink>
    <RouterLink to="/admin/orders" class="btn-ghost"><Icon name="list" :size="18" />Перейти к заказам</RouterLink>
    <a href="/catalog" target="_blank" class="btn-ghost"><Icon name="grid" :size="18" />Открыть каталог</a>
    <RouterLink to="/admin/customers" class="btn-ghost"><Icon name="users" :size="18" />База клиентов</RouterLink>
  </section>
</template>
