<script setup lang="ts">
// Доска заказов: колонки по статусам, карточку можно перетащить в соседний статус (на телефоне — кнопка «Статус»).
// Показываются заказы в работе и последние завершённые; полный список и поиск по истории — во вкладке «Список».
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { adminApi, type OrderList } from '@/api/admin'
import { ApiError } from '@/api/client'
import { ORDER_STATUS, type OrderStatus } from '@/api/types'
import { money } from '@/api/format'
import Icon from '@/components/Icon.vue'
import OrderDrawer from '@/components/admin/OrderDrawer.vue'

const props = defineProps<{ query: Record<string, unknown>; tick?: number; senior?: boolean }>()
const COLS: { s: OrderStatus; hint: string }[] = [
  { s: 'new', hint: 'Ждут менеджера' }, { s: 'accepted', hint: 'Подтверждены' }, { s: 'processing', hint: 'Закупка и сборка' },
  { s: 'awaiting', hint: 'Решение клиента' }, { s: 'assembled', hint: 'Готовы к выдаче' }, { s: 'done', hint: 'Последние' },
]
// Завершённые — по кнопке: доска про то, что в работе
const showDone = ref(localStorage.getItem('adm_board_done') === '1')
watch(showDone, (v) => localStorage.setItem('adm_board_done', v ? '1' : '0'))
const cols = computed(() => COLS.filter((c) => c.s !== 'done' || showDone.value))
type Item = OrderList['items'][number]
const items = ref<Item[]>([])
const transitions = ref<Record<string, OrderStatus[]>>({})
const error = ref('')
const drag = ref<Item | null>(null)
const over = ref<OrderStatus | null>(null)
const moving = ref<number | null>(null)
const menu = ref<number | null>(null)
const drawer = ref<number | null>(null)

async function load() {
  try {
    const q = { ...props.query, status: undefined }
    const [a, d] = await Promise.all([
      adminApi<OrderList>('/admin/orders', { query: { ...q, status: ['new', 'accepted', 'processing', 'awaiting', 'assembled'], limit: 100 } }),
      adminApi<OrderList>('/admin/orders', { query: { ...q, status: ['done'], limit: 12 } }),
    ])
    items.value = [...a.items, ...d.items]; transitions.value = a.transitions; error.value = ''
  } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
watch(() => [JSON.stringify(props.query), props.tick], load)
const col = (s: OrderStatus) => items.value.filter((o) => o.status === s)
const sum = (s: OrderStatus) => col(s).reduce((a, o) => a + o.total, 0)
const can = (o: Item | null, s: OrderStatus) => !!o && o.status !== s && (transitions.value[o.status] ?? []).includes(s)

async function move(o: Item, s: OrderStatus) {
  menu.value = null
  if (!can(o, s)) return
  const prev = o.status
  o.status = s
  let force = false
  for (;;) {
    moving.value = o.id
    try {
      await adminApi(`/admin/orders/${o.id}/status`, { method: 'POST', retry: true, body: { status: s, force } })
      return
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.data?.code === 'order_busy') {
        moving.value = null
        if (confirm(`${e.message}\n\nВсё равно перевести?`)) { force = true; continue }
        o.status = prev
        error.value = e.message
        return
      }
      o.status = prev
      error.value = (e as Error).message
      return
    } finally { moving.value = null }
  }
}
function onDrop(s: OrderStatus) { if (drag.value) move(drag.value, s); drag.value = null; over.value = null }

const today = new Date(); today.setHours(0, 0, 0, 0)
function due(d: string | null) {
  if (!d) return null
  const x = new Date(d + 'T00:00:00'), days = Math.round((x.getTime() - today.getTime()) / 864e5)
  if (days < 0) return { t: 'просрочен', cls: 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-200' }
  if (days === 0) return { t: 'сегодня', cls: 'bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-100' }
  if (days === 1) return { t: 'завтра', cls: 'bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-200' }
  return { t: x.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }), cls: 'bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100' }
}
const DOT: Record<OrderStatus, string> = { new: 'bg-wine-600', accepted: 'bg-sky-500', processing: 'bg-amber-500', awaiting: 'bg-violet-500',
  assembled: 'bg-teal-500', done: 'bg-emerald-500', cancelled: 'bg-stone-400' }
const total = computed(() => items.value.filter((o) => o.status !== 'done').length)
const closeMenu = () => { menu.value = null }
onMounted(() => document.addEventListener('click', closeMenu))
onBeforeUnmount(() => document.removeEventListener('click', closeMenu))  // иначе каждый заход на доску копит обработчики
defineExpose({ reload: load, total })
</script>

<template>
  <p v-if="error" class="card mt-4 p-4 text-sm text-red-700">{{ error }}</p>
  <div class="mt-4 flex items-center justify-between gap-3">
    <p class="text-sm muted">В работе: <b class="tabular-nums text-ink dark:text-wine-50">{{ total }}</b><span class="hidden lg:inline"> · перетащите карточку, чтобы сменить статус</span></p>
    <label class="flex shrink-0 cursor-pointer items-center gap-2 text-sm font-medium"><input v-model="showDone" type="checkbox" class="toggle" />Завершённые</label>
  </div>
  <div class="no-scrollbar -mx-4 mt-3 flex snap-x snap-mandatory gap-3 overflow-x-auto px-4 pb-4 sm:-mx-8 sm:px-8">
    <section v-for="c in cols" :key="c.s" class="flex w-[82vw] max-w-[300px] shrink-0 snap-start flex-col rounded-3xl bg-wine-50/60 p-2 transition dark:bg-night-card/60 sm:w-64 lg:w-auto lg:min-w-[208px] lg:max-w-none lg:flex-1"
      :class="[over === c.s && can(drag, c.s) ? 'ring-2 ring-wine-400' : '', drag && !can(drag, c.s) && drag.status !== c.s ? 'opacity-40' : '']"
      @dragover.prevent="over = c.s" @dragleave="over = over === c.s ? null : over" @drop.prevent="onDrop(c.s)">
      <header class="flex items-center gap-2 px-2 pb-2 pt-1.5">
        <span class="h-2.5 w-2.5 shrink-0 rounded-full" :class="DOT[c.s]" />
        <p class="min-w-0 flex-1 truncate text-sm font-semibold">{{ ORDER_STATUS[c.s].label }}</p>
        <span class="rounded-full bg-white px-2 py-0.5 text-xs font-semibold tabular-nums shadow-card dark:bg-night-line dark:shadow-none">{{ col(c.s).length }}</span>
      </header>
      <p class="px-2 pb-2 text-[11px] muted">{{ c.hint }}<template v-if="col(c.s).length"> · {{ money(sum(c.s)) }}</template></p>
      <ul class="nice-scroll flex max-h-[calc(100dvh-20rem)] min-h-24 flex-col gap-2 overflow-y-auto">
        <li v-for="o in col(c.s)" :key="o.id" :draggable="!moving" class="group relative cursor-grab rounded-2xl bg-white p-3 shadow-card transition active:cursor-grabbing dark:bg-night-card dark:shadow-none dark:ring-1 dark:ring-night-line"
          :class="[moving === o.id ? 'animate-pulse' : '', drag?.id === o.id ? 'opacity-50' : 'hover:shadow-lift']"
          @dragstart="drag = o" @dragend="drag = null; over = null" @click="drawer = o.id">
          <div class="flex items-center gap-2">
            <p class="font-semibold tabular-nums">№{{ o.number }}</p>
            <span v-if="o.kind === 'preorder'" class="shrink-0 rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-semibold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">предзаказ</span>
            <span v-if="due(o.desired_date)" class="shrink-0 whitespace-nowrap rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="due(o.desired_date)!.cls">{{ due(o.desired_date)!.t }}</span>
            <span class="ml-auto shrink-0 whitespace-nowrap text-sm font-semibold tabular-nums">{{ money(o.total) }}</span>
          </div>
          <p class="mt-1 truncate text-sm">{{ o.contact.name }}</p>
          <p v-if="o.contact.company" class="truncate text-xs muted">{{ o.contact.company }}</p>
          <div class="mt-2 flex flex-wrap items-center gap-1">
            <span class="text-[11px] muted">{{ o.positions }} поз.</span>
            <span v-if="o.unread" class="inline-flex items-center gap-0.5 rounded-full bg-wine-700 px-1.5 py-0.5 text-[10px] font-bold text-white"><Icon name="chat" :size="10" />{{ o.unread }}</span>
            <span v-if="o.problems" class="inline-flex items-center gap-0.5 rounded-full bg-red-100 px-1.5 py-0.5 text-[10px] font-bold text-red-700 dark:bg-red-900/40 dark:text-red-200"><Icon name="alert" :size="10" />{{ o.problems }}</span>
            <span v-if="o.decisions" class="rounded-full bg-violet-100 px-1.5 py-0.5 text-[10px] font-bold text-violet-800 dark:bg-violet-900/40 dark:text-violet-200">ждём клиента</span>
            <span v-if="o.has_request" class="rounded-full bg-orange-500 px-1.5 py-0.5 text-[10px] font-bold text-white">Запрос клиента</span>
            <span v-if="o.claim_status === 'open'" class="rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-900 dark:bg-amber-900/40 dark:text-amber-100">претензия</span>
            <span v-if="senior" class="ml-auto truncate text-[11px]" :class="o.manager ? 'muted' : 'font-semibold text-amber-700 dark:text-amber-300'">{{ o.manager || 'без менеджера' }}</span>
          </div>
          <!-- Смена статуса без перетаскивания (телефон, клавиатура) -->
          <div class="absolute right-1.5 top-1.5" @click.stop>
            <button v-if="(transitions[o.status] ?? []).length" type="button" class="grid h-7 w-7 place-items-center rounded-full bg-white/90 muted shadow-card transition dark:bg-night-line lg:opacity-0 lg:group-hover:opacity-100"
              aria-label="Сменить статус" @click="menu = menu === o.id ? null : o.id"><Icon name="more" :size="15" /></button>
            <div v-if="menu === o.id" class="absolute right-0 top-8 z-20 w-52 rounded-2xl bg-white p-1.5 shadow-lift dark:bg-night-card dark:ring-1 dark:ring-night-line">
              <p class="px-2.5 pb-1 pt-1.5 text-[11px] font-semibold uppercase tracking-wide muted">Перевести в</p>
              <button v-for="s in transitions[o.status]" :key="s" type="button" class="flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm hover:bg-wine-50 dark:hover:bg-night-line" @click="move(o, s)">
                <span class="h-2 w-2 rounded-full" :class="DOT[s]" />{{ ORDER_STATUS[s].label }}
              </button>
            </div>
          </div>
        </li>
        <li v-if="!col(c.s).length" class="grid min-h-24 place-items-center rounded-2xl border-2 border-dashed border-wine-100 text-xs muted dark:border-night-line">Пусто</li>
      </ul>
    </section>
  </div>
  <OrderDrawer :order-id="drawer" @close="drawer = null" @changed="load" />
</template>
