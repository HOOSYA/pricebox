<script setup lang="ts">
// Предзаказ: сводка для закупки по кругу (что и сколько заказали все клиенты) и расписание приёма.
// Круг — один период приёма («пн 10:00 — вт 18:00»); заказы круга складываются в одну таблицу.
import { computed, onMounted, reactive, ref } from 'vue'
import { adminApi, downloadAdmin } from '@/api/admin'
import { money, plural, itemIcon } from '@/api/format'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'
import ChipScroller from '@/components/ChipScroller.vue'
import { useLive } from '@/composables/live'

interface Period { from_day: number; from: string; to_day: number; to: string }
interface State { enabled: boolean; open: boolean; round: string | null; closes_at: string | null; next_open: string | null; schedule: string; mode: string }
interface Line {
  product_id: number | null; custom?: boolean; title: string; image: string | null; pack_qty: number | null; qty: number; units: number
  amount: number; clients: number; orders: { order_id: number; number: number; qty: number; client: string }[]
}
interface Summary {
  state: State; round: string | null; label: string; see_clients: boolean
  rounds: { round: string; label: string; orders: number; clients: number }[]
  lines: Line[]; totals: { positions: number; qty: number; units: number; orders: number; clients: number; amount: number }
}

const DAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const data = ref<Summary | null>(null)
const round = ref<string | null>(null)
const error = ref('')
const q = ref('')
const open = reactive<Record<string, boolean>>({})
const exporting = ref(false)

async function load() {
  try {
    data.value = await adminApi<Summary>('/admin/preorder/summary', { query: { round: round.value ?? undefined } })
    round.value = data.value.round
  } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
useLive('/admin/events', true, (e) => { if ((e.kind === 'new' || e.kind === 'reconnect') && !sheet.value) load() })
function pick(r: string) { round.value = r; load() }

const lines = computed(() => {
  const t = q.value.trim().toLowerCase()
  return (data.value?.lines ?? []).filter((l) => !t || l.title.toLowerCase().includes(t))
})
const key = (l: Line) => String(l.product_id ?? l.title)
const when = (iso: string | null) => {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.toLocaleDateString('ru-RU', { weekday: 'short', day: 'numeric', month: 'long' })}, ${d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`
}
const status = computed(() => {
  const s = data.value?.state
  if (!s) return null
  if (s.open) return { on: true, text: s.closes_at ? `Открыт до ${when(s.closes_at)}` : 'Открыт' }
  return { on: false, text: s.next_open ? `Закрыт · откроется ${when(s.next_open)}` : 'Закрыт' }
})

async function exportXlsx() {
  exporting.value = true
  try { await downloadAdmin('/admin/preorder/summary.xlsx', { round: round.value ?? undefined }, `predzakaz-${(round.value ?? 'all').slice(0, 10)}.xlsx`) }
  catch (e) { error.value = (e as Error).message } finally { exporting.value = false }
}

// ---- Расписание
const sheet = ref(false)
const busy = ref(false)
const form = reactive<{ mode: string; periods: Period[]; show_prices: boolean }>({ mode: 'auto', periods: [], show_prices: true })
async function openSettings() {
  error.value = ''
  try {
    const r = await adminApi<{ settings: { mode: string; periods: Period[]; show_prices: boolean } }>('/admin/preorder/settings')
    Object.assign(form, { mode: r.settings.mode, periods: r.settings.periods.map((p) => ({ ...p })), show_prices: r.settings.show_prices })
    if (!form.periods.length) form.periods.push({ from_day: 0, from: '10:00', to_day: 1, to: '18:00' })
    sheet.value = true
  } catch (e) { error.value = (e as Error).message }
}
function addPeriod() {
  const last = form.periods[form.periods.length - 1]
  const d = last ? Math.min(6, last.to_day + 2) : 0
  form.periods.push({ from_day: d, from: '10:00', to_day: Math.min(6, d + 1), to: '18:00' })
}
async function save() {
  busy.value = true; error.value = ''
  try {
    await adminApi('/admin/preorder/settings', { method: 'PUT', body: { ...form } })
    sheet.value = false
    round.value = null
    await load()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function quick(mode: 'open' | 'closed' | 'auto') {
  busy.value = true; error.value = ''
  try {
    const r = await adminApi<{ settings: { periods: Period[]; show_prices: boolean } }>('/admin/preorder/settings')
    await adminApi('/admin/preorder/settings', { method: 'PUT', body: { mode, periods: r.settings.periods, show_prices: r.settings.show_prices } })
    round.value = null
    await load()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <div class="flex items-end justify-between gap-3">
    <div class="min-w-0">
      <h1 class="h-serif text-3xl">Предзаказ</h1>
      <p v-if="status" class="mt-1 flex items-center gap-1.5 text-sm" :class="status.on ? 'font-semibold text-emerald-700 dark:text-emerald-400' : 'muted'">
        <span class="h-2 w-2 shrink-0 rounded-full" :class="status.on ? 'bg-emerald-500' : 'bg-stone-400'" />{{ status.text }}
      </p>
    </div>
    <button class="btn-ghost h-10 shrink-0 px-3 text-sm" @click="openSettings"><Icon name="calendar" :size="16" />Расписание</button>
  </div>

  <!-- Быстро открыть/закрыть вне расписания -->
  <div v-if="data" class="mt-4 flex flex-wrap gap-2">
    <button v-if="!data.state.open" class="btn-primary h-10 px-4 text-sm" :disabled="busy" @click="quick('open')"><Icon name="check" :size="16" />Открыть сейчас</button>
    <button v-else class="btn-ghost h-10 px-4 text-sm" :disabled="busy" @click="quick('closed')"><Icon name="x" :size="16" />Закрыть сейчас</button>
    <button v-if="data.state.mode !== 'auto'" class="btn-ghost h-10 px-4 text-sm" :disabled="busy" @click="quick('auto')"><Icon name="clock" :size="16" />По расписанию</button>
  </div>
  <p v-if="data?.state.schedule" class="mt-2 text-xs muted">Расписание: {{ data.state.schedule }}</p>
  <p v-if="error" class="card mt-4 p-4 text-sm text-red-700 dark:text-red-300">{{ error }}</p>

  <!-- Круги -->
  <ChipScroller v-if="data?.rounds.length" class="-mx-4 mt-5 lg:mx-0" flush-lg :active-key="round">
    <button v-for="r in data.rounds" :key="r.round" class="chip h-9 snap-start" :class="{ 'chip-active': round === r.round }"
      :data-active="round === r.round" @click="pick(r.round)">
      {{ r.round === data.state.round ? 'Текущий' : r.label }}<span class="tabular-nums opacity-60">{{ r.orders }}</span>
    </button>
  </ChipScroller>

  <!-- Итог круга -->
  <section v-if="data && data.round" class="mt-4 grid grid-cols-3 gap-2 sm:grid-cols-4">
    <div class="card p-3"><p class="text-xs muted">Заказов</p><p class="text-xl font-bold tabular-nums">{{ data.totals.orders }}</p></div>
    <div class="card p-3"><p class="text-xs muted">Клиентов</p><p class="text-xl font-bold tabular-nums">{{ data.totals.clients }}</p></div>
    <div class="card p-3"><p class="text-xs muted">Упаковок</p><p class="text-xl font-bold tabular-nums">{{ data.totals.qty }}</p></div>
    <div class="card col-span-3 p-3 sm:col-span-1"><p class="text-xs muted">Сумма</p><p class="text-xl font-bold tabular-nums">{{ money(data.totals.amount) }}</p></div>
  </section>

  <div v-if="data?.lines.length" class="mt-4 flex gap-2">
    <label class="relative min-w-0 flex-1">
      <Icon name="search" :size="18" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 muted" />
      <input v-model="q" type="search" class="input h-11 pl-10" placeholder="Позиция" />
    </label>
    <button class="btn-ghost h-11 w-11 shrink-0 p-0 sm:w-auto sm:px-4" :disabled="exporting" aria-label="Выгрузить в Excel" @click="exportXlsx">
      <Icon name="download" :size="18" /><span class="hidden text-sm sm:inline">{{ exporting ? 'Готовим…' : 'Excel' }}</span></button>
  </div>

  <ul v-if="lines.length" class="mt-3 space-y-2">
    <li v-for="l in lines" :key="key(l)" class="card overflow-hidden">
      <button class="flex w-full items-center gap-3 p-3 text-left" :disabled="!data?.see_clients" :aria-expanded="!!open[key(l)]" @click="open[key(l)] = !open[key(l)]">
        <img v-if="l.image" :src="l.image" alt="" class="h-14 w-12 shrink-0 rounded-xl object-cover" loading="lazy" />
        <span v-else class="grid h-14 w-12 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="18" /></span>
        <span class="min-w-0 flex-1">
          <span class="line-clamp-2 text-sm font-semibold leading-snug">{{ l.title }}</span>
          <span class="mt-0.5 block text-xs muted"><span v-if="l.custom" class="mr-1 rounded-md bg-sky-100 px-1.5 py-0.5 text-[10px] font-bold uppercase text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">нет в каталоге</span>{{ l.clients }} {{ plural(l.clients, 'клиент', 'клиента', 'клиентов') }}<template v-if="l.pack_qty"> · {{ l.units }} шт.</template></span>
        </span>
        <span class="shrink-0 text-right">
          <span class="block text-xl font-bold tabular-nums text-wine-800 dark:text-wine-50">{{ l.qty }}</span>
          <span class="block text-[11px] muted">уп.</span>
        </span>
        <Icon v-if="data?.see_clients" name="chevron" :size="16" class="shrink-0 muted transition" :class="{ 'rotate-90': open[key(l)] }" />
      </button>
      <ul v-if="open[key(l)]" class="divide-y divide-wine-50 border-t border-wine-50 dark:divide-night-line dark:border-night-line">
        <li v-for="o in l.orders" :key="o.order_id">
          <RouterLink :to="`/admin/orders/${o.order_id}`" class="flex items-center gap-3 px-4 py-2.5 text-sm hover:bg-wine-50/50 dark:hover:bg-night-line/40">
            <span class="min-w-0 flex-1 truncate">{{ o.client }} <span class="muted">· №{{ o.number }}</span></span>
            <span class="shrink-0 font-semibold tabular-nums">{{ o.qty }} уп.</span>
          </RouterLink>
        </li>
      </ul>
    </li>
  </ul>
  <div v-else-if="data" class="card mt-4 px-6 py-12 text-center">
    <Icon name="calendar" :size="36" class="mx-auto text-wine-300" />
    <p class="mt-3 font-semibold">{{ q ? 'Ничего не найдено' : 'Предзаказов пока нет' }}</p>
    <p class="mt-1 text-sm muted">{{ data.state.open ? 'Клиенты видят каталог предзаказа — заказы появятся здесь.' : 'Откройте предзаказ или задайте расписание.' }}</p>
  </div>

  <BottomSheet :open="sheet" title="Расписание предзаказа" @close="sheet = false">
    <div class="space-y-5">
      <div class="seg" role="tablist">
        <button v-for="m in [['auto', 'По графику'], ['open', 'Открыт'], ['closed', 'Закрыт']]" :key="m[0]" type="button" class="seg-item"
          :class="{ 'seg-on': form.mode === m[0] }" @click="form.mode = m[0]">{{ m[1] }}</button>
      </div>
      <div>
        <p class="text-sm font-semibold">Круги приёма за неделю</p>
        <p class="text-xs muted">Сколько раз в неделю и в какие дни клиенты видят предзаказ. Вне этих часов его не видно.</p>
        <ul class="mt-3 space-y-2">
          <li v-for="(p, i) in form.periods" :key="i" class="rounded-2xl bg-wine-50/60 p-3 dark:bg-night-line/60">
            <div class="flex items-center justify-between">
              <span class="text-xs font-semibold uppercase tracking-wide muted">Круг {{ i + 1 }}</span>
              <button type="button" class="grid h-8 w-8 place-items-center rounded-full muted hover:bg-white dark:hover:bg-night-card" aria-label="Удалить круг" @click="form.periods.splice(i, 1)"><Icon name="trash" :size="16" /></button>
            </div>
            <div class="mt-1 grid grid-cols-[1.75rem_minmax(0,1fr)_minmax(0,1fr)] items-center gap-2 text-sm">
              <span class="muted">с</span>
              <select v-model.number="p.from_day" class="input h-11 w-full min-w-0 px-3"><option v-for="(d, k) in DAYS" :key="k" :value="k">{{ d }}</option></select>
              <input v-model="p.from" type="time" class="input time-input h-11 w-full min-w-0 px-3" required />
              <span class="muted">до</span>
              <select v-model.number="p.to_day" class="input h-11 w-full min-w-0 px-3"><option v-for="(d, k) in DAYS" :key="k" :value="k">{{ d }}</option></select>
              <input v-model="p.to" type="time" class="input time-input h-11 w-full min-w-0 px-3" required />
            </div>
          </li>
        </ul>
        <button v-if="form.periods.length < 7" type="button" class="btn-ghost mt-2 h-10 w-full text-sm" @click="addPeriod"><Icon name="plus" :size="16" />Добавить круг</button>
      </div>
      <label class="flex cursor-pointer items-center justify-between gap-3">
        <span class="min-w-0"><span class="block text-sm font-medium">Показывать цены</span>
          <span class="block text-xs muted">Цена из последнего прайса, где была позиция. Выключите — цену назовёт менеджер.</span></span>
        <input v-model="form.show_prices" type="checkbox" class="toggle" />
      </label>
      <button class="btn-primary w-full" :disabled="busy" @click="save">{{ busy ? 'Сохраняем…' : 'Сохранить' }}</button>
    </div>
  </BottomSheet>
</template>
