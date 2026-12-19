<script setup lang="ts">
// Закупка: что купить/собрать по активным заказам. Товар — одна карточка с общим количеством;
// «Проблема» отмечает сразу все (или выбранные) заказы с этим товаром, «Нашлось» — снимает отметку.
// «Отметить товар» — любой товар из прайса без заказа: отметка ложится на активные и на новые заказы.
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { api } from '@/api/client'
import { ITEM_STATUS, ORDER_STATUS, type ItemStatus, type OrderStatus, type Product } from '@/api/types'
import { dayMonth, plural, itemIcon } from '@/api/format'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'
import { useLive } from '@/composables/live'

interface Line { order_id: number; number: number; item_id: number; qty: number; status: ItemStatus; status_label: string; status_note: string | null; desired_date: string | null; order_status: OrderStatus }
interface Group { product_id: number | null; title: string; pack_qty: number | null; image: string | null; qty: number; lines: Line[] }
interface Mark { product_id: number; title: string; pack_qty: number | null; image: string | null; in_price: boolean; status: Problem; note: string | null; by: string | null; at: string }

const PROBLEMS = ['missing', 'quality', 'missort', 'check'] as const
type Problem = (typeof PROBLEMS)[number]
const PROBLEM_ICON: Record<Problem, string> = { missing: 'x', quality: 'alert', missort: 'refresh', check: 'clock' }
const isProblem = (l: Line) => (PROBLEMS as readonly string[]).includes(l.status)
const actionable = (l: Line) => !['replace', 'replaced', 'removed'].includes(l.status)

const rows = ref<Group[]>([])
const marks = ref<Mark[]>([])
const markOf = (pid: number | null) => (pid == null ? undefined : marks.value.find((m) => m.product_id === pid))
const loaded = ref(false)
const error = ref('')
const q = ref('')
const view = ref<'all' | 'problems'>('all')
const day = ref<string>('all') // all | none | YYYY-MM-DD
const open = reactive<Record<string, boolean>>({})

async function load() {
  try { const r = await adminApi<{ items: Group[]; marks: Mark[] }>('/admin/supply'); rows.value = r.items; marks.value = r.marks }
  catch (e) { error.value = (e as Error).message } finally { loaded.value = true }
}
onMounted(load)
useLive('/admin/events', true, (e) => { if (e.kind !== 'message' && e.kind !== 'read' && !sheet.value && !pm.open) load() })

// ---- Даты получения: «Сегодня», «Завтра», дальше по числам
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const today = iso(new Date())
const tomorrow = iso(new Date(Date.now() + 864e5))
const dayLabel = (d: string) => d === 'none' ? 'Без даты' : d === today ? 'Сегодня' : d === tomorrow ? 'Завтра' : d < today ? `${dayMonth(d)} (прошла)` : dayMonth(d)
const days = computed(() => {
  const set = new Set<string>()
  for (const g of rows.value) for (const l of g.lines) if (l.status !== 'removed') set.add(l.desired_date ?? 'none')
  return [...set].sort((a, b) => (a === 'none' ? 1 : b === 'none' ? -1 : a.localeCompare(b)))
})
const lineInDay = (l: Line) => day.value === 'all' || (l.desired_date ?? 'none') === day.value

// ---- Что показываем: группы с учётом даты, поиска и вкладки
const keyOf = (g: Group) => String(g.product_id ?? g.title)
const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return rows.value
    .map((g) => {
      const lines = g.lines.filter(lineInDay)
      const live = lines.filter((l) => l.status !== 'removed')
      return { ...g, lines, qty: live.reduce((a, l) => a + l.qty, 0), problems: lines.filter(isProblem) }
    })
    .filter((g) => g.lines.length && (!t || g.title.toLowerCase().includes(t)) && (view.value === 'all' || g.problems.length))
    .sort((a, b) => (b.problems.length ? 1 : 0) - (a.problems.length ? 1 : 0) || a.title.localeCompare(b.title, 'ru'))
})
const shownMarks = computed(() => {
  const t = q.value.trim().toLowerCase()
  return marks.value.filter((m) => !t || m.title.toLowerCase().includes(t))
})
const counts = computed(() => {
  const groups = rows.value.filter((g) => g.lines.some(lineInDay))
  const base = groups.map((g) => g.lines.filter(lineInDay))
  const withProblem = new Set(groups.filter((g) => g.lines.some((l) => lineInDay(l) && isProblem(l))).map(keyOf))
  for (const m of marks.value) withProblem.add(String(m.product_id))
  return { all: base.length, problems: withProblem.size,
    packs: base.reduce((a, ls) => a + ls.filter((l) => l.status !== 'removed').reduce((x, l) => x + l.qty, 0), 0) }
})
type Shown = (typeof shown.value)[number]
// Плашка состояния товара: одна проблема на все заказы — её название; разные — «проблемы в N заказах»
function badge(g: Shown) {
  if (!g.problems.length) return null
  const kinds = new Set(g.problems.map((l) => l.status))
  const note = g.problems.find((l) => l.status_note)?.status_note
  const st = g.problems[0].status as Problem
  return { cls: ITEM_STATUS[st].cls, text: kinds.size === 1 ? ITEM_STATUS[st].label : `Проблемы в ${g.problems.length} ${plural(g.problems.length, 'заказе', 'заказах', 'заказах')}`, note, icon: PROBLEM_ICON[st] }
}

// ---- Отметки
const busy = ref(false)
async function setStatus(lines: Line[], status: string, note: string | null) {
  busy.value = true; error.value = ''
  try {
    for (const l of lines) await adminApi(`/admin/orders/${l.order_id}/items/${l.item_id}/status`, { method: 'PUT', body: { status, note } })
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false; await load() }
}
async function found(g: Shown) {
  if (markOf(g.product_id)) await unmark(g.product_id!)
  else await setStatus(g.problems, 'ok', null)
}

const sheet = ref<Shown | null>(null)
const form = reactive({ status: 'missing' as Problem, note: '', picked: {} as Record<number, boolean>, remember: true })
function report(g: Shown) {
  const cur = g.problems[0]
  Object.assign(form, { status: (cur?.status as Problem) ?? 'missing', note: cur?.status_note ?? '', remember: g.product_id != null })
  form.picked = Object.fromEntries(g.lines.filter(actionable).map((l) => [l.item_id, true]))
  sheet.value = g
}
const pickedLines = computed(() => sheet.value?.lines.filter((l) => actionable(l) && form.picked[l.item_id]) ?? [])
async function saveReport() {
  const g = sheet.value!
  if (!pickedLines.value.length && !form.remember) return
  const note = form.note.trim() || null
  if (form.remember && g.product_id != null) {
    try { await putMark(g.product_id, form.status, note, false) } catch (e) { error.value = (e as Error).message; return }
  } else if (markOf(g.product_id)) {
    await adminApi(`/admin/supply/marks/${g.product_id}`, { method: 'DELETE', query: { orders: false } })
  }
  await setStatus(pickedLines.value, form.status, note)
  sheet.value = null
}

// ---- Отметка на товар целиком: любой товар из прайса, без заказа
const putMark = (pid: number, status: Problem, note: string | null, orders: boolean) =>
  adminApi<{ marks: Mark[]; orders: number }>(`/admin/supply/marks/${pid}`, { method: 'PUT', body: { status, note, orders } })
const flash = ref('')
async function unmark(pid: number) {
  busy.value = true; error.value = ''; flash.value = ''
  try { await adminApi(`/admin/supply/marks/${pid}`, { method: 'DELETE' }) }
  catch (e) { error.value = (e as Error).message } finally { busy.value = false; await load() }
}

type Pick = { id: number; title: string; image: string | null }
const pm = reactive({ open: false, q: '', found: [] as Product[], pick: null as Pick | null, status: 'missing' as Problem, note: '' })
let st: number | undefined
watch(() => pm.q, (v) => {
  clearTimeout(st)
  st = window.setTimeout(async () => {
    if (v.trim().length < 2) { pm.found = []; return }
    pm.found = (await api<{ items: Product[] }>('/catalog/products', { query: { q: v.trim(), limit: 20 } })).items
  }, 250)
})
function markProduct(m?: Mark) {
  Object.assign(pm, { open: true, q: '', found: [], pick: m ? { id: m.product_id, title: m.title, image: m.image } : null,
    status: m?.status ?? 'missing', note: m?.note ?? '' })
}
// Сколько активных заказов с этим товаром (в пределах того, что видит сотрудник)
const pmOrders = computed(() => {
  const g = pm.pick && rows.value.find((x) => x.product_id === pm.pick!.id)
  return g ? g.lines.filter(actionable).length : 0
})
async function saveMark() {
  if (!pm.pick) return
  busy.value = true; error.value = ''; flash.value = ''
  try {
    const r = await putMark(pm.pick.id, pm.status, pm.note.trim() || null, true)
    flash.value = `«${pm.pick.title}»: ${ITEM_STATUS[pm.status].label.toLowerCase()}` +
      (r.orders ? ` · отмечено в ${r.orders} ${plural(r.orders, 'заказе', 'заказах', 'заказах')}` : '')
    pm.open = false
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false; await load() }
}
const since = (at: string) => dayMonth(at.slice(0, 10))
</script>

<template>
  <div class="flex items-end justify-between gap-3">
    <div>
      <h1 class="h-serif text-3xl">Закупка</h1>
      <p v-if="loaded" class="mt-1 text-sm tabular-nums muted">{{ counts.all }} {{ plural(counts.all, 'товар', 'товара', 'товаров') }} · {{ counts.packs }} уп.</p>
    </div>
    <button class="btn-ghost h-10 shrink-0 px-3 text-sm" @click="markProduct()"><Icon name="alert" :size="16" />Отметить товар</button>
  </div>

  <!-- К какому дню -->
  <div v-if="days.length > 1" class="no-scrollbar -mx-4 mt-4 flex gap-2 overflow-x-auto px-4 sm:mx-0 sm:flex-wrap sm:px-0">
    <button class="chip h-9" :class="{ 'chip-active': day === 'all' }" @click="day = 'all'">Все даты</button>
    <button v-for="d in days" :key="d" class="chip h-9 whitespace-nowrap" :class="{ 'chip-active': day === d }" @click="day = d">{{ dayLabel(d) }}</button>
  </div>

  <div class="mt-3 flex gap-2">
    <div class="grid shrink-0 grid-cols-2 gap-1 rounded-2xl bg-wine-50 p-1 dark:bg-night-line" role="tablist">
      <button role="tab" :aria-selected="view === 'all'" class="h-9 rounded-xl px-3 text-sm font-semibold" :class="view === 'all' ? 'bg-white shadow-sm dark:bg-night-card' : 'muted'" @click="view = 'all'">
        Все <span class="tabular-nums opacity-60">{{ counts.all }}</span></button>
      <button role="tab" :aria-selected="view === 'problems'" class="h-9 rounded-xl px-3 text-sm font-semibold" :class="view === 'problems' ? 'bg-white shadow-sm dark:bg-night-card' : 'muted'" @click="view = 'problems'">
        Проблемы <span class="tabular-nums" :class="counts.problems ? 'text-red-600 dark:text-red-300' : 'opacity-60'">{{ counts.problems }}</span></button>
    </div>
    <label class="relative min-w-0 flex-1">
      <Icon name="search" :size="18" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 muted" />
      <input v-model="q" type="search" class="input h-11 pl-10" placeholder="Товар" />
    </label>
  </div>
  <p v-if="error" class="card mt-4 p-4 text-sm text-red-700 dark:text-red-300">{{ error }}</p>
  <p v-if="flash" class="card mt-4 p-4 text-sm text-emerald-700 dark:text-emerald-300">{{ flash }}</p>

  <!-- Отметки на товары: действуют и на новые заказы -->
  <section v-if="shownMarks.length" class="mt-4">
    <h2 class="text-sm font-semibold muted">Отмечено на товар · {{ shownMarks.length }}</h2>
    <ul class="mt-2 space-y-2">
      <li v-for="m in shownMarks" :key="m.product_id" class="card overflow-hidden ring-1 ring-red-200 dark:ring-red-900/50">
        <div class="flex items-center gap-3 p-3">
          <img v-if="m.image" :src="m.image" alt="" class="h-14 w-12 shrink-0 rounded-xl object-cover" loading="lazy" />
          <span v-else class="grid h-14 w-12 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="18" /></span>
          <div class="min-w-0 flex-1">
            <p class="text-sm font-semibold leading-snug">{{ m.title }}</p>
            <p class="mt-0.5 text-xs muted">с {{ since(m.at) }}<template v-if="m.by"> · {{ m.by }}</template><template v-if="!m.in_price"> · нет в прайсе</template></p>
          </div>
        </div>
        <div class="flex items-center gap-2 border-t border-wine-50 px-3 py-2 dark:border-night-line">
          <span class="flex min-w-0 flex-1 items-center gap-1.5 rounded-xl px-2 py-1 text-xs font-semibold" :class="ITEM_STATUS[m.status].cls">
            <Icon :name="PROBLEM_ICON[m.status]" :size="14" class="shrink-0" /><span class="truncate">{{ ITEM_STATUS[m.status].label }}<template v-if="m.note"> · {{ m.note }}</template></span>
          </span>
          <button class="btn-ghost h-9 w-9 shrink-0 p-0" :disabled="busy" aria-label="Изменить отметку" title="Изменить отметку" @click="markProduct(m)"><Icon name="edit" :size="16" /></button>
          <button class="btn h-9 shrink-0 bg-emerald-600 px-3 text-sm text-white hover:bg-emerald-700" :disabled="busy" @click="unmark(m.product_id)"><Icon name="check" :size="16" />Нашлось</button>
        </div>
      </li>
    </ul>
    <h2 v-if="shown.length" class="mt-5 text-sm font-semibold muted">По заказам</h2>
  </section>

  <ul class="space-y-2" :class="shownMarks.length ? 'mt-2' : 'mt-4'">
    <li v-for="g in shown" :key="keyOf(g)" class="card overflow-hidden" :class="g.problems.length ? 'ring-1 ring-red-200 dark:ring-red-900/50' : ''">
      <div class="flex items-center gap-3 p-3">
        <button class="flex min-w-0 flex-1 items-center gap-3 text-left" :aria-expanded="!!open[keyOf(g)]" @click="open[keyOf(g)] = !open[keyOf(g)]">
          <img v-if="g.image" :src="g.image" alt="" class="h-14 w-12 shrink-0 rounded-xl object-cover" loading="lazy" />
          <span v-else class="grid h-14 w-12 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="18" /></span>
          <span class="min-w-0 flex-1">
            <span class="line-clamp-2 text-sm font-semibold leading-snug">{{ g.title }}</span>
            <span class="mt-0.5 flex items-center gap-1 text-xs muted">
              {{ g.lines.length }} {{ plural(g.lines.length, 'заказ', 'заказа', 'заказов') }}
              <Icon name="chevron" :size="14" class="transition-transform" :class="open[keyOf(g)] ? 'rotate-90' : ''" />
            </span>
          </span>
          <span class="shrink-0 text-right">
            <b class="block text-2xl leading-none tabular-nums">{{ g.qty }}</b>
            <span class="text-[11px] muted">уп.<template v-if="g.pack_qty && g.pack_qty > 1"> · {{ g.qty * g.pack_qty }} шт.</template></span>
          </span>
        </button>
        <!-- без отметки — только значок «Проблема» в той же строке (отдельная строка «Без проблем» удваивала список) -->
        <button v-if="!badge(g) && g.lines.some(actionable)" class="-mr-1 grid h-10 w-10 shrink-0 place-items-center rounded-full text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line"
          :disabled="busy" aria-label="Отметить проблему" title="Отметить проблему" @click="report(g)"><Icon name="alert" :size="18" /></button>
      </div>

      <!-- Состояние и действия — только когда есть отметка -->
      <div v-if="badge(g)" class="flex items-center gap-2 border-t border-wine-50 px-3 py-2 dark:border-night-line">
        <template v-if="badge(g)">
          <span class="flex min-w-0 flex-1 items-center gap-1.5 rounded-xl px-2 py-1 text-xs font-semibold" :class="badge(g)!.cls">
            <Icon :name="badge(g)!.icon" :size="14" class="shrink-0" /><span class="truncate">{{ badge(g)!.text }}<template v-if="badge(g)!.note"> · {{ badge(g)!.note }}</template></span>
          </span>
          <button class="btn-ghost h-9 w-9 shrink-0 p-0" :disabled="busy" aria-label="Изменить отметку" title="Изменить отметку" @click="report(g)"><Icon name="edit" :size="16" /></button>
          <button class="btn h-9 shrink-0 bg-emerald-600 px-3 text-sm text-white hover:bg-emerald-700" :disabled="busy" @click="found(g)"><Icon name="check" :size="16" />Нашлось</button>
        </template>
      </div>

      <!-- По заказам -->
      <ul v-if="open[keyOf(g)]" class="divide-y divide-wine-50 border-t border-wine-50 bg-wine-50/30 px-3 dark:divide-night-line dark:border-night-line dark:bg-night-line/20">
        <li v-for="l in g.lines" :key="l.item_id" class="flex items-center gap-2 py-2 text-sm" :class="l.status === 'removed' ? 'opacity-50' : ''">
          <RouterLink :to="`/admin/orders/${l.order_id}`" class="font-semibold text-wine-700 dark:text-wine-300">№{{ l.number }}</RouterLink>
          <span class="tabular-nums" :class="l.status === 'removed' ? 'line-through' : ''">{{ l.qty }} уп.</span>
          <span class="text-xs muted">{{ l.desired_date ? `к ${dayMonth(l.desired_date)}` : ORDER_STATUS[l.order_status].label }}</span>
          <span v-if="l.status !== 'ok'" class="ml-auto truncate rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="ITEM_STATUS[l.status].cls">{{ ITEM_STATUS[l.status].label }}</span>
        </li>
      </ul>
    </li>
  </ul>

  <div v-if="loaded && !shown.length && !shownMarks.length" class="card mt-4 px-6 py-14 text-center">
    <Icon :name="view === 'problems' ? 'check' : 'truck'" :size="36" class="mx-auto text-wine-300" />
    <p class="mt-3 font-semibold">{{ view === 'problems' ? 'Проблем нет' : q ? 'Ничего не нашлось' : 'Нечего закупать' }}</p>
    <p v-if="!q && view === 'all'" class="mt-1 text-sm muted">Здесь появятся товары из принятых заказов</p>
  </div>

  <!-- Что с товаром -->
  <BottomSheet :open="!!sheet" :title="sheet?.title" @close="sheet = null">
    <template v-if="sheet">
      <div class="grid grid-cols-2 gap-2">
        <button v-for="st in PROBLEMS" :key="st" type="button" class="flex h-14 items-center gap-2 rounded-2xl border-2 px-3 text-left text-sm font-semibold transition"
          :class="form.status === st ? 'border-wine-700 bg-wine-700 text-white dark:border-wine-500 dark:bg-wine-600' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
          @click="form.status = st"><Icon :name="PROBLEM_ICON[st]" :size="18" class="shrink-0" />{{ ITEM_STATUS[st].label }}</button>
      </div>
      <input v-model="form.note" class="input mt-3 h-11" maxlength="500" enterkeyhint="done" placeholder="Пояснение: «будет в среду», «только 60 см»" />

      <p class="mt-4 text-sm font-semibold">В каких заказах</p>
      <ul class="mt-1 divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="l in sheet.lines.filter(actionable)" :key="l.item_id">
          <label class="flex cursor-pointer items-center gap-3 py-2.5 text-sm">
            <input v-model="form.picked[l.item_id]" type="checkbox" class="h-5 w-5 shrink-0 accent-wine-700" />
            <span class="font-semibold">№{{ l.number }}</span>
            <span class="tabular-nums">{{ l.qty }} уп.</span>
            <span class="ml-auto text-xs muted">{{ l.desired_date ? `к ${dayMonth(l.desired_date)}` : '' }}</span>
          </label>
        </li>
      </ul>
      <label v-if="sheet.product_id != null" class="mt-3 flex cursor-pointer items-start gap-3 rounded-2xl bg-wine-50/60 p-3 text-sm dark:bg-night-line/40">
        <input v-model="form.remember" type="checkbox" class="mt-0.5 h-5 w-5 shrink-0 accent-wine-700" />
        <span><b>И для новых заказов</b><span class="block text-xs muted">Пока не нажмёте «Нашлось», товар в новых заказах будет сразу с этой отметкой</span></span>
      </label>
      <button class="btn-primary mt-4 w-full" :disabled="busy || (!pickedLines.length && !form.remember)" @click="saveReport">
        Отметить: {{ ITEM_STATUS[form.status].label.toLowerCase() }}<template v-if="pickedLines.length > 1"> · {{ pickedLines.length }} {{ plural(pickedLines.length, 'заказ', 'заказа', 'заказов') }}</template>
      </button>
      <p class="mt-2 text-center text-xs muted">Менеджеры получат уведомление и предложат клиентам замену</p>
    </template>
  </BottomSheet>

  <!-- Отметить любой товар из прайса -->
  <BottomSheet :open="pm.open" :title="pm.pick ? 'Что с товаром' : 'Какой товар'" @close="pm.open = false">
    <template v-if="!pm.pick">
      <label data-sheet-pin class="relative block">
        <Icon name="search" :size="18" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 muted" />
        <input v-model="pm.q" type="search" enterkeyhint="search" autocomplete="off" class="input h-11 pl-10 text-sm" placeholder="Сорт, длина, цвет" />
      </label>
      <ul class="mt-1 divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="p in pm.found" :key="p.id">
          <button class="flex w-full items-center gap-3 py-2.5 text-left active:bg-wine-50/60" @click="pm.pick = { id: p.id, title: p.title, image: p.image?.thumb ?? null }">
            <img v-if="p.image?.thumb" :src="p.image.thumb" alt="" class="h-11 w-11 shrink-0 rounded-xl object-cover" />
            <span v-else class="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="16" /></span>
            <span class="min-w-0 flex-1 text-sm leading-snug">{{ p.title }}</span>
            <span v-if="markOf(p.id)" class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="ITEM_STATUS[markOf(p.id)!.status].cls">{{ ITEM_STATUS[markOf(p.id)!.status].label }}</span>
          </button>
        </li>
      </ul>
      <p v-if="pm.q.trim().length >= 2 && !pm.found.length" class="py-6 text-center text-sm muted">Ничего не нашлось</p>
      <p v-else-if="pm.q.trim().length < 2" class="py-6 text-center text-sm muted">Найдите товар в текущем прайсе — даже если его ещё никто не заказал</p>
    </template>
    <template v-else>
      <div class="flex items-center gap-3">
        <img v-if="pm.pick.image" :src="pm.pick.image" alt="" class="h-12 w-12 shrink-0 rounded-xl object-cover" />
        <p class="min-w-0 flex-1 text-sm font-semibold leading-snug">{{ pm.pick.title }}</p>
        <button v-if="!markOf(pm.pick.id)" class="btn-ghost h-9 shrink-0 px-3 text-xs" @click="pm.pick = null">Другой</button>
      </div>
      <div class="mt-4 grid grid-cols-2 gap-2">
        <button v-for="s in PROBLEMS" :key="s" type="button" class="flex h-14 items-center gap-2 rounded-2xl border-2 px-3 text-left text-sm font-semibold transition"
          :class="pm.status === s ? 'border-wine-700 bg-wine-700 text-white dark:border-wine-500 dark:bg-wine-600' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
          @click="pm.status = s"><Icon :name="PROBLEM_ICON[s]" :size="18" class="shrink-0" />{{ ITEM_STATUS[s].label }}</button>
      </div>
      <input v-model="pm.note" class="input mt-3 h-11" maxlength="500" enterkeyhint="done" placeholder="Пояснение: «весь брак», «пришла 50 см вместо 60»" />
      <p class="mt-3 text-sm muted">
        <template v-if="pmOrders">Отметка встанет в {{ pmOrders }} {{ plural(pmOrders, 'активный заказ', 'активных заказа', 'активных заказов') }} и во все новые.</template>
        <template v-else>В активных заказах товара нет — отметка встанет в новые заказы.</template>
        Снять — кнопкой «Нашлось».
      </p>
      <button class="btn-primary mt-4 w-full" :disabled="busy" @click="saveMark">Отметить: {{ ITEM_STATUS[pm.status].label.toLowerCase() }}</button>
    </template>
  </BottomSheet>
</template>
