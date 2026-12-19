<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { ApiError } from '@/api/client'
import Icon from '@/components/Icon.vue'
import { deliveryIcon, deliveryPlace } from '@/composables/delivery'
import type { Delivery } from '@/api/types'
import BottomSheet from '@/components/BottomSheet.vue'
import SwipeRow from '@/components/admin/SwipeRow.vue'
import { useLive } from '@/composables/live'

const props = defineProps<{ id: string }>()
const router = useRouter()

type Mark = 'short' | 'missing' | 'quality' | 'missort'
interface Item {
  id: number; pos?: number; title: string; qty: number; pack_qty: number | null; image: string | null
  kind: string | null; variety: string | null; color: string | null; length: number | null; country: string | null; plantation: string | null
  picked: number | null; mark: Mark | null; mark_label: string | null; mark_note: string | null; mark_qty: number | null
  replaced: boolean; waiting_client: boolean; problem: boolean; problem_label: string | null
}
interface Detail {
  id: number; number: number; status: string; kind: string; shop: string; manager: { id: number | null; name: string | null }
  wh_state: 'picking' | 'picked' | null; wh_by: string | null; wh_by_id: number | null
  progress: { total: number; done: number; marks: number }; items: Item[]; delivery: Delivery | null
}
const d = ref<Detail | null>(null)
const me = ref<number | null>(null)
const error = ref('')
const busy = ref(false)

async function load() {
  try { d.value = await adminApi<Detail>(`/admin/warehouse/${props.id}`); error.value = '' } catch (e) { error.value = (e as Error).message }
}
onMounted(async () => {
  await load()
  try { me.value = (await adminApi<{ me: number }>('/admin/warehouse')).me } catch { /* не критично */ }
  wake()
})
let lt = 0
useLive('/admin/events', true, (e) => { if (e.order_id === Number(props.id)) { clearTimeout(lt); lt = window.setTimeout(load, 500) } })

// Экран не гаснет, пока идёт сборка
let lock: { release: () => Promise<void> } | null = null
async function wake() { try { lock = await (navigator as unknown as { wakeLock?: { request: (t: string) => Promise<typeof lock> } }).wakeLock?.request('screen') ?? null } catch { /* нет поддержки */ } }
const onVis = () => { if (document.visibilityState === 'visible') wake() }
document.addEventListener('visibilitychange', onVis)
onUnmounted(() => { document.removeEventListener('visibilitychange', onVis); lock?.release().catch(() => {}); clearTimeout(toastT) })

const done = (it: Item) => (it.picked ?? 0) >= it.qty || !!it.mark
// Вид списка — выбирает кладовщик, запоминается на этом телефоне:
//  kind  — по видам (обход склада: вид → плантация → название), list — одним списком по алфавиту, компактно,
//  order — как в заказе (с номерами позиций, удобно сверять с накладной)
type View = 'kind' | 'list' | 'order'
const VIEWS: { k: View; l: string }[] = [{ k: 'kind', l: 'По видам' }, { k: 'list', l: 'Списком' }, { k: 'order', l: 'Как в заказе' }]
const VIEW_KEY = 'pick-view'
const view = ref<View>((() => { try { const v = localStorage.getItem(VIEW_KEY); return v === 'list' || v === 'order' ? v : 'kind' } catch { return 'kind' } })())
function setView(v: View) { view.value = v; try { localStorage.setItem(VIEW_KEY, v) } catch { /* приватный режим */ } }
const compact = computed(() => view.value === 'list')
// Подсказку про свайпы показываем, пока кладовщик не собрал хотя бы одну позицию
const HINT_KEY = 'pick-hint-done'
const hintSeen = ref((() => { try { return !!localStorage.getItem(HINT_KEY) } catch { return false } })())
// Сначала то, что ещё собрать; ниже — с отметкой; в самом низу — взятое
const groups = computed(() => {
  const todo = (d.value?.items ?? []).filter((i) => !done(i))
  if (view.value === 'list') return [['', [...todo].sort((a, b) => a.title.localeCompare(b.title, 'ru'))]] as [string, Item[]][]
  if (view.value === 'order') return [['', [...todo].sort((a, b) => (a.pos ?? 0) - (b.pos ?? 0))]] as [string, Item[]][]
  const by = new Map<string, Item[]>()
  for (const i of todo) { const k = i.kind || 'Другое'; if (!by.has(k)) by.set(k, []); by.get(k)!.push(i) }
  return [...by.entries()]
})
const marked = computed(() => (d.value?.items ?? []).filter((i) => i.mark))
const taken = computed(() => (d.value?.items ?? []).filter((i) => !i.mark && (i.picked ?? 0) >= i.qty))
const allDone = computed(() => !!d.value && d.value.progress.done >= d.value.progress.total)
const closed = computed(() => d.value?.wh_state === 'picked' || d.value?.status === 'assembled')
const otherPicker = computed(() => d.value?.wh_state === 'picking' && d.value.wh_by_id && me.value && d.value.wh_by_id !== me.value)

async function call(path: string, body?: unknown) {
  busy.value = true
  try {
    d.value = await adminApi<Detail>(`/admin/warehouse/${props.id}${path}`, { method: 'POST', body })
    return true
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && (e.data as { detail?: { code?: string } })?.detail?.code === 'taken') {
      if (confirm(`Заказ собирает ${d.value?.wh_by || 'другой кладовщик'}. Забрать сборку себе?`)) {
        await adminApi(`/admin/warehouse/${props.id}/start`, { method: 'POST', body: { force: true } })
        return call(path, body)
      }
    } else alert((e as Error).message)
    return false
  } finally { busy.value = false }
}

// ---- Отмена последнего действия (5 секунд)
const toast = ref<{ text: string; undo: () => Promise<unknown> } | null>(null)
let toastT = 0
function showToast(text: string, undo: () => Promise<unknown>) {
  toast.value = { text, undo }; clearTimeout(toastT); toastT = window.setTimeout(() => (toast.value = null), 5000)
}
async function undo() { const t = toast.value; toast.value = null; if (t) await t.undo() }

async function swipeRight(it: Item) {
  if (closed.value) return
  if (!hintSeen.value) { hintSeen.value = true; try { localStorage.setItem(HINT_KEY, '1') } catch { /* приватный режим */ } }
  const prev = it.picked
  if ((it.picked ?? 0) >= it.qty && !it.mark) {  // уже взято — свайп снимает «взял»
    if (await call(`/items/${it.id}/pick`, { picked: null })) showToast(`Снято: ${it.title}`, () => call(`/items/${it.id}/pick`, { picked: prev }))
    return
  }
  if (await call(`/items/${it.id}/pick`, { picked: it.qty })) showToast(`Взял: ${it.title} · ${it.qty} уп.`, () => call(`/items/${it.id}/pick`, { picked: prev }))
}

// ---- Меню влево: взял меньше, нет, пересорт, качество
const sheet = ref<Item | null>(null)
const form = ref<{ mark: Mark; qty: number; note: string }>({ mark: 'short', qty: 0, note: '' })
function swipeLeft(it: Item) {
  if (closed.value) return
  sheet.value = it
  form.value = { mark: it.mark || 'short', qty: it.mark === 'short' ? (it.mark_qty ?? 0) : Math.max(0, it.qty - 1), note: it.mark_note || '' }
}
const MARKS: { k: Mark; l: string; hint: string }[] = [
  { k: 'short', l: 'Взял меньше', hint: 'есть не всё количество' },
  { k: 'missing', l: 'Нет на складе', hint: 'совсем нет' },
  { k: 'missort', l: 'Пересорт', hint: 'приехал другой сорт или цвет' },
  { k: 'quality', l: 'Качество', hint: 'брак, вялые, побитые' },
]
async function saveMark() {
  const it = sheet.value!; const f = form.value
  const prev = { mark: it.mark, qty: it.mark_qty, note: it.mark_note, picked: it.picked }
  if (await call(`/items/${it.id}/mark`, { mark: f.mark, qty: f.mark === 'short' ? f.qty : null, note: f.note.trim() || null })) {
    sheet.value = null
    showToast(`Отметка: ${it.title}`, async () => {
      await call(`/items/${it.id}/mark`, prev.mark ? { mark: prev.mark, qty: prev.qty, note: prev.note } : { mark: null })
      if (!prev.mark) await call(`/items/${it.id}/pick`, { picked: prev.picked })
    })
  }
}
async function clearMark() {
  const it = sheet.value!
  if (await call(`/items/${it.id}/mark`, { mark: null })) { await call(`/items/${it.id}/pick`, { picked: null }); sheet.value = null }
}

async function start(force = false) {
  busy.value = true
  try {
    d.value = await adminApi<Detail>(`/admin/warehouse/${props.id}/start`, { method: 'POST', body: { force } })
    navigator.vibrate?.(30)
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && !force && confirm(`Заказ собирает ${d.value?.wh_by || 'другой кладовщик'}. Забрать сборку себе?`)) { busy.value = false; return start(true) }
    alert((e as Error).message)
  } finally { busy.value = false }
}
async function takeAll() {
  const it = sheet.value!
  sheet.value = null
  if (it.mark && !(await call(`/items/${it.id}/mark`, { mark: null }))) return
  const prev = it.picked
  if (await call(`/items/${it.id}/pick`, { picked: it.qty })) showToast(`Взял: ${it.title} · ${it.qty} уп.`, () => call(`/items/${it.id}/pick`, { picked: prev }))
}

async function finish() {
  if (!confirm('Заказ собран? Менеджер получит уведомление и подтвердит.')) return
  if (await call('/done')) navigator.vibrate?.([40, 60, 40])
}
async function reopen() { if (confirm('Вернуть заказ в сборку?')) await call('/reopen') }

// ---- Замок: пока руки заняты, касания не срабатывают. Снять — удерживать кнопку 1 секунду
const locked = ref(false)
const hold = ref(0)
let holdT = 0, holdStart = 0
function holdDown() {
  holdStart = Date.now(); cancelAnimationFrame(holdT)
  const step = () => { hold.value = Math.min(1, (Date.now() - holdStart) / 1000); if (hold.value >= 1) { locked.value = false; hold.value = 0; navigator.vibrate?.(30) } else holdT = requestAnimationFrame(step) }
  holdT = requestAnimationFrame(step)
}
function holdUp() { cancelAnimationFrame(holdT); hold.value = 0 }

const facts = (i: Item) => [i.plantation, i.color, i.length ? `${i.length} см` : null, i.country].filter(Boolean) as string[]
</script>

<template>
  <div class="mx-auto max-w-3xl pb-40">
    <div class="flex items-center gap-3">
      <button class="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-white shadow-card dark:bg-night-card" aria-label="К стене заказов" @click="router.push('/admin/warehouse')"><Icon name="back" :size="20" /></button>
      <div class="min-w-0 flex-1">
        <p class="text-xl font-bold leading-tight">№{{ d?.number }} <span class="font-normal muted">· {{ d?.manager.name || 'без менеджера' }}</span></p>
        <p class="truncate text-sm muted">{{ d?.shop }}</p>
        <p v-if="d?.delivery" class="mt-0.5 flex items-start gap-1 text-xs font-medium text-wine-800 dark:text-wine-100"><Icon :name="deliveryIcon(d.delivery.type)" :size="14" class="mt-px shrink-0" />
          <span class="line-clamp-2">{{ d.delivery.type_label }}<template v-if="deliveryPlace(d.delivery)"> · {{ deliveryPlace(d.delivery) }}</template></span></p>
      </div>
      <button class="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-wine-700 text-white shadow-card" aria-label="Заблокировать касания" @click="locked = true"><Icon name="lock" :size="20" /></button>
    </div>
    <p v-if="error" class="card mt-4 p-4 text-sm">{{ error }}</p>

    <template v-if="d">
      <div class="mt-4">
        <div class="flex items-baseline justify-between text-sm">
          <span class="font-semibold tabular-nums">{{ d.progress.done }} из {{ d.progress.total }}</span>
          <span v-if="otherPicker" class="text-amber-700 dark:text-amber-300">собирает {{ d.wh_by }}</span>
          <span v-else-if="closed" class="font-semibold text-emerald-700 dark:text-emerald-300">{{ d.status === 'assembled' ? 'Менеджер подтвердил' : 'Собран · ждёт менеджера' }}</span>
        </div>
        <div class="mt-1.5 h-2.5 overflow-hidden rounded-full bg-wine-50 dark:bg-night-line">
          <div class="h-full rounded-full transition-all" :class="allDone ? 'bg-emerald-500' : 'bg-wine-600'" :style="{ width: (d.progress.done / Math.max(1, d.progress.total)) * 100 + '%' }" />
        </div>
        <p v-if="!closed && !hintSeen" class="mt-2 text-xs muted">Свайп вправо — взял · влево или касание — меньше, нет, пересорт, качество</p>
        <div v-if="!closed && d.items.length > 1" class="mt-3 flex gap-1 rounded-2xl bg-wine-50/70 p-1 dark:bg-night-line/60" role="tablist" aria-label="Вид списка">
          <button v-for="v in VIEWS" :key="v.k" type="button" role="tab" :aria-selected="view === v.k" class="h-9 flex-1 rounded-xl text-[13px] font-semibold transition"
            :class="view === v.k ? 'bg-white text-wine-800 shadow-sm dark:bg-night-card dark:text-wine-100' : 'muted'" @click="setView(v.k)">{{ v.l }}</button>
        </div>
      </div>

      <section v-for="[kind, list] in groups" :key="kind || view" :class="kind ? 'mt-5' : 'mt-3'">
        <p v-if="kind" class="px-1 text-xs font-bold uppercase tracking-wide muted">{{ kind }}</p>
        <ul class="card mt-2 divide-y divide-wine-50 overflow-hidden dark:divide-night-line">
          <li v-for="it in list" :key="it.id">
            <SwipeRow :disabled="busy || closed" right-label="✓ Взял" left-label="Меньше · нет · пересорт" @right="swipeRight(it)" @left="swipeLeft(it)" @tap="swipeLeft(it)">
              <div class="flex items-center gap-3 px-3" :class="compact ? 'py-2' : 'py-3'">
                <span v-if="view === 'order'" class="w-6 shrink-0 text-right text-sm font-bold tabular-nums muted">{{ it.pos }}</span>
                <img v-if="it.image" :src="it.image" class="shrink-0 object-cover" :class="compact ? 'h-11 w-10 rounded-lg' : 'h-16 w-14 rounded-xl'" alt="" draggable="false" />
                <div class="min-w-0 flex-1">
                  <p class="font-semibold leading-snug" :class="compact ? 'text-[15px]' : ''">{{ it.title }}</p>
                  <p v-if="facts(it).length" class="mt-0.5 muted" :class="compact ? 'truncate text-[11px]' : 'text-xs'">{{ facts(it).join(' · ') }}</p>
                  <p v-if="it.replaced" class="mt-1 text-xs font-semibold text-sky-700 dark:text-sky-300">замена по согласию клиента</p>
                  <p v-if="it.waiting_client" class="mt-1 text-xs font-semibold text-violet-700 dark:text-violet-300">клиенту предложена замена — ждём ответа</p>
                  <p v-if="it.problem" class="mt-1 text-xs font-semibold text-red-700 dark:text-red-300">{{ it.problem_label }} (отметка закупки)</p>
                </div>
                <div class="shrink-0 text-right">
                  <p class="text-2xl font-bold leading-none tabular-nums">{{ it.qty }}<span class="ml-0.5 text-sm font-semibold">уп.</span></p>
                  <p v-if="it.pack_qty && it.pack_qty > 1" class="mt-1 text-xs font-semibold tabular-nums muted">по {{ it.pack_qty }} шт.</p>
                </div>
              </div>
            </SwipeRow>
          </li>
        </ul>
      </section>

      <section v-if="marked.length" class="mt-5">
        <p class="px-1 text-xs font-bold uppercase tracking-wide text-amber-700 dark:text-amber-300">С отметкой · увидит менеджер</p>
        <ul class="card mt-2 divide-y divide-wine-50 overflow-hidden dark:divide-night-line">
          <li v-for="it in marked" :key="it.id">
            <SwipeRow :disabled="busy || closed" right-label="Взял всё" left-label="Изменить" @right="swipeRight(it)" @left="swipeLeft(it)" @tap="swipeLeft(it)">
              <div class="flex items-center gap-3 bg-amber-50/70 px-3 py-3 dark:bg-amber-900/15">
                <img v-if="it.image" :src="it.image" class="h-12 w-10 shrink-0 rounded-lg object-cover" alt="" draggable="false" />
                <div class="min-w-0 flex-1">
                  <p class="text-sm font-semibold">{{ it.title }}</p>
                  <p class="text-xs font-semibold text-amber-800 dark:text-amber-200">{{ it.mark_label }}<template v-if="it.mark === 'short'">: {{ it.mark_qty }} из {{ it.qty }} уп.</template></p>
                  <p v-if="it.mark_note" class="text-xs muted">{{ it.mark_note }}</p>
                </div>
                <p class="shrink-0 text-lg font-bold tabular-nums">{{ it.qty }}<span class="text-xs">уп.</span></p>
              </div>
            </SwipeRow>
          </li>
        </ul>
      </section>

      <section v-if="taken.length" class="mt-5">
        <p class="px-1 text-xs font-bold uppercase tracking-wide text-emerald-700 dark:text-emerald-300">Взято · {{ taken.length }}</p>
        <ul class="card mt-2 divide-y divide-wine-50 overflow-hidden dark:divide-night-line">
          <li v-for="it in taken" :key="it.id">
            <SwipeRow :disabled="busy || closed" right-label="Снять «взял»" right-tone="undo" left-label="Отметка" @right="swipeRight(it)" @left="swipeLeft(it)" @tap="swipeLeft(it)">
              <div class="flex items-center gap-3 px-3 py-2.5 opacity-60">
                <span class="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-emerald-600 text-white"><Icon name="check" :size="16" /></span>
                <p class="min-w-0 flex-1 truncate text-sm">{{ it.title }}</p>
                <p class="shrink-0 text-sm font-semibold tabular-nums">{{ it.qty }} уп.</p>
              </div>
            </SwipeRow>
          </li>
        </ul>
      </section>
    </template>
  </div>

  <!-- Низ: «Собрано» -->
  <div v-if="d" class="fixed inset-x-0 bottom-0 z-40 border-t border-wine-100/70 bg-white/95 px-4 pt-3 backdrop-blur-xl dark:border-night-line dark:bg-night-card/95 lg:left-64"
    :style="{ paddingBottom: 'calc(12px + var(--safe-bottom))' }">
    <div class="mx-auto max-w-3xl">
      <button v-if="!closed && !d.wh_state" class="btn-primary h-14 w-full text-base" :disabled="busy" @click="start()">
        <Icon name="box" :size="20" />Начать сборку
      </button>
      <button v-else-if="!closed && otherPicker" class="btn-ghost h-14 w-full text-base" :disabled="busy" @click="start()">
        Собирает {{ d.wh_by }} · забрать себе
      </button>
      <button v-else-if="!closed" class="btn-primary h-14 w-full text-base" :disabled="!allDone || busy" @click="finish">
        <Icon name="check" :size="20" />{{ allDone ? 'Собрано' : `Осталось ${d.progress.total - d.progress.done}` }}
      </button>
      <button v-else-if="d.status !== 'assembled'" class="btn-ghost h-12 w-full" :disabled="busy" @click="reopen">Вернуть в сборку</button>
      <p v-else class="py-3 text-center text-sm font-semibold text-emerald-700 dark:text-emerald-300">Сборка подтверждена менеджером</p>
    </div>
  </div>

  <!-- Отмена -->
  <Transition name="fade">
    <div v-if="toast" class="fixed inset-x-4 z-50 mx-auto flex max-w-md items-center gap-3 rounded-2xl bg-ink px-4 py-3 text-sm text-white shadow-lift dark:bg-wine-900"
      :style="{ bottom: 'calc(92px + var(--safe-bottom))' }">
      <span class="min-w-0 flex-1 truncate">{{ toast.text }}</span>
      <button class="flex shrink-0 items-center gap-1 font-bold text-wine-200" @click="undo"><Icon name="undo" :size="16" />Отменить</button>
    </div>
  </Transition>

  <!-- Замок -->
  <div v-if="locked" class="fixed inset-0 z-[60] touch-none bg-black/25 backdrop-blur-[1px]" @contextmenu.prevent>
    <div class="absolute inset-x-0 flex flex-col items-center" :style="{ bottom: 'calc(28px + var(--safe-bottom))' }">
      <button class="relative grid h-20 w-20 place-items-center rounded-full bg-white text-wine-800 shadow-lift dark:bg-night-card dark:text-wine-100"
        aria-label="Удерживайте, чтобы разблокировать" @pointerdown.prevent="holdDown" @pointerup="holdUp" @pointerleave="holdUp" @pointercancel="holdUp">
        <svg class="absolute inset-0 -rotate-90" viewBox="0 0 80 80"><circle cx="40" cy="40" r="37" fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="round"
          :stroke-dasharray="232.5" :stroke-dashoffset="232.5 * (1 - hold)" class="text-wine-600" /></svg>
        <Icon name="lock" :size="28" />
      </button>
      <p class="mt-3 rounded-full bg-white/90 px-3 py-1 text-sm font-semibold text-ink dark:bg-night-card/90 dark:text-white">Удерживайте, чтобы разблокировать</p>
    </div>
  </div>

  <BottomSheet :open="!!sheet" :title="sheet?.title" @close="sheet = null">
    <template v-if="sheet">
      <p class="text-sm muted">Нужно {{ sheet.qty }} уп.<template v-if="sheet.pack_qty && sheet.pack_qty > 1"> по {{ sheet.pack_qty }} шт.</template> · отметку сначала увидит менеджер</p>
      <button v-if="(sheet.picked ?? 0) < sheet.qty || sheet.mark" class="mt-3 flex h-14 w-full items-center justify-center gap-2 rounded-2xl bg-emerald-600 text-base font-bold text-white active:bg-emerald-700"
        :disabled="busy" @click="takeAll"><Icon name="check" :size="20" />Взял всё · {{ sheet.qty }} уп.</button>
      <p class="mt-4 text-xs font-semibold uppercase tracking-wide muted">Или отметка</p>
      <div class="mt-2 grid grid-cols-2 gap-2">
        <button v-for="m in MARKS" :key="m.k" class="rounded-2xl border-2 p-3 text-left transition"
          :class="form.mark === m.k ? 'border-wine-600 bg-wine-50 dark:bg-night-line' : 'border-wine-100 dark:border-night-line'" @click="form.mark = m.k">
          <span class="block font-semibold">{{ m.l }}</span><span class="block text-xs muted">{{ m.hint }}</span>
        </button>
      </div>
      <div v-if="form.mark === 'short'" class="mt-4 flex items-center justify-between gap-3 rounded-2xl bg-wine-50 p-3 dark:bg-night-line">
        <span class="text-sm font-semibold">Взял упаковок</span>
        <div class="flex items-center gap-2">
          <button class="grid h-11 w-11 place-items-center rounded-full bg-white text-xl font-bold shadow-card dark:bg-night-card" :disabled="form.qty <= 0" @click="form.qty--">−</button>
          <span class="w-16 text-center text-2xl font-bold tabular-nums">{{ form.qty }}<span class="text-sm muted"> / {{ sheet.qty }}</span></span>
          <button class="grid h-11 w-11 place-items-center rounded-full bg-white text-xl font-bold shadow-card dark:bg-night-card" :disabled="form.qty >= sheet.qty - 1" @click="form.qty++">+</button>
        </div>
      </div>
      <textarea v-model="form.note" rows="2" class="input mt-3 h-auto resize-none py-3 text-sm" placeholder="Комментарий для менеджера (необязательно)" />
      <button class="btn-primary mt-3 h-12 w-full" :disabled="busy" @click="saveMark">Отметить</button>
      <button v-if="sheet.mark" class="btn-ghost mt-2 h-11 w-full" :disabled="busy" @click="clearMark">Снять отметку</button>
    </template>
  </BottomSheet>
</template>
