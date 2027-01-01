<script setup lang="ts">
// Клиент сам меняет заказ по правилам магазина (order.can): состав, дата и доставка, отмена.
// direct — применяется сразу; request — уходит менеджеру запросом, статус запроса виден здесь же.
import { computed, ref, watch } from 'vue'
import { api, newKey } from '@/api/client'
import type { CustomerPoint, DeliveryInput, Order, Product } from '@/api/types'
import { dayMonth, itemIcon, money, packPrice } from '@/api/format'
import { deliveryBody, deliveryValid } from '@/composables/delivery'
import { useAuth } from '@/stores/auth'
import BottomSheet from './BottomSheet.vue'
import DeliveryPicker from './DeliveryPicker.vue'
import Icon from './Icon.vue'
import QtyStepper from './QtyStepper.vue'

const props = defineProps<{ order: Order }>()
const emit = defineEmits<{ update: [Order]; note: [string] }>()
const auth = useAuth()

const can = computed(() => props.order.can ?? { items_add: null, items_remove: null, cancel: null, delivery: null })
const canAdd = computed(() => !!can.value.items_add)
const canRemove = computed(() => !!can.value.items_remove)
const itemsMode = computed(() => can.value.items_add ?? can.value.items_remove)
const req = computed(() => props.order.change_request ?? null)
const anyAction = computed(() => !!(itemsMode.value || can.value.delivery || can.value.cancel))
const closed = computed(() => ['assembled', 'done', 'cancelled'].includes(props.order.status))
const modeHint = (m: 'direct' | 'request' | null | undefined) => (m === 'request' ? 'Менеджер подтвердит' : 'Изменится сразу')

// ── Состав ──────────────────────────────────────────────
// Эти позиции клиент не меняет сам: убранная, предложена замена (сначала ответ), уже заменённая
const FIXED: Record<string, string> = { removed: 'Убрана', replace: 'Ждёт вашего ответа', replaced: 'Заменена' }
interface Draft { id: number; title: string; image: string | null; unit_price: number; qty0: number; qty: number; fixed: string | null }
interface Added { product_id: number; title: string; image: string | null; unit_price: number | null; qty: number }
const itemsOpen = ref(false)
const drafts = ref<Draft[]>([])
const added = ref<Added[]>([])
const itemsBusy = ref(false)
const itemsError = ref('')
let itemsKey = ''

function openItems() {
  drafts.value = (props.order.items ?? []).filter((it) => it.status !== 'removed').map((it) => ({
    id: it.id, title: it.title, image: it.image, unit_price: it.unit_price, qty0: it.qty, qty: it.qty,
    fixed: FIXED[it.status ?? 'ok'] ?? null,
  }))
  added.value = []; itemsError.value = ''; search.value = ''; results.value = []; adding.value = false
  itemsKey = newKey()
  itemsOpen.value = true
}
function setQty(d: Draft, v: number) {
  const lo = canRemove.value ? 1 : d.qty0
  const hi = canAdd.value ? 999 : d.qty0
  d.qty = Math.max(lo, Math.min(hi, v))
}
const changes = computed(() => drafts.value.filter((d) => !d.fixed && d.qty !== d.qty0).map((d) => ({ id: d.id, qty: d.qty })))
const dirty = computed(() => changes.value.length > 0 || added.value.length > 0)
const estimate = computed(() => {
  const base = drafts.value.reduce((s, d) => s + d.unit_price * d.qty, 0)
  const extra = added.value.reduce((s, a) => s + (a.unit_price ?? 0) * a.qty, 0)
  return (base + extra) * (1 - (props.order.discount_pct ?? 0) / 100)
})
const leftLines = computed(() => drafts.value.filter((d) => d.qty > 0).length + added.value.length)

async function saveItems() {
  itemsError.value = ''
  if (!leftLines.value) { itemsError.value = 'В заказе не останется позиций — если он не нужен, отмените заказ'; return }
  itemsBusy.value = true
  try {
    const o = await api<Order>(`/orders/${props.order.id}/edit/items`, {
      method: 'POST', idem: itemsKey,
      body: { changes: changes.value, add: added.value.map((a) => ({ product_id: a.product_id, qty: a.qty })) },
    })
    emit('update', o)
    itemsOpen.value = false
    emit('note', itemsMode.value === 'request' ? 'Запрос отправлен менеджеру — он подтвердит изменения.' : 'Состав заказа изменён.')
  } catch (e) { itemsError.value = (e as Error).message; itemsKey = newKey() } finally { itemsBusy.value = false }
}

// Добавление из прайса (предзаказ — из каталога предзаказа)
const adding = ref(false)
const search = ref('')
const results = ref<Product[]>([])
const searching = ref(false)
let timer: number | undefined
let seq = 0
watch(search, (q) => {
  clearTimeout(timer)
  timer = window.setTimeout(() => find(q), 300)
})
async function find(q: string) {
  const my = ++seq
  searching.value = true
  try {
    const path = props.order.kind === 'preorder' ? '/preorder/products' : '/catalog/products'
    const r = await api<{ items: Product[] }>(path, { query: { q: q.trim() || undefined, limit: 30 } })
    if (my === seq) results.value = r.items
  } catch (e) { if (my === seq) { results.value = []; itemsError.value = (e as Error).message } } finally { if (my === seq) searching.value = false }
}
function startAdding() { adding.value = true; itemsError.value = ''; if (!results.value.length) find(search.value) }
function priceOf(p: Product): number | null { return p.price_hidden ? null : packPrice(p) }
function inOrder(p: Product) { return added.value.find((a) => a.product_id === p.id) }
function addProduct(p: Product) {
  const a = inOrder(p)
  if (a) { a.qty = Math.min(999, a.qty + 1); return }
  added.value.push({ product_id: p.id, title: p.title, image: p.image?.thumb ?? null, unit_price: priceOf(p), qty: 1 })
}
function setAddedQty(a: Added, v: number) { a.qty = Math.max(1, Math.min(999, v)) }
function dropAdded(a: Added) { added.value = added.value.filter((x) => x !== a) }

// ── Дата и доставка ─────────────────────────────────────
const dlvOpen = ref(false)
const dlvBusy = ref(false)
const dlvError = ref('')
const date = ref('')
const delivery = ref<DeliveryInput>({ type: 'pickup' })
const points = ref<CustomerPoint[]>([])
const org = computed(() => !!props.order.org_id)
let dlvKey = ''
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10)
const maxDate = () => new Date(Date.now() + 90 * 86400000).toISOString().slice(0, 10)

async function openDelivery() {
  const d = props.order.delivery
  date.value = props.order.desired_date ?? ''
  delivery.value = d ? { type: d.type, point_id: d.point_id ?? null } : { type: 'pickup' }
  dlvError.value = ''; dlvKey = newKey()
  dlvInit = JSON.stringify(delivery.value)
  dlvOpen.value = true
  try { points.value = (await api<{ items: CustomerPoint[] }>('/me/points')).items } catch { points.value = [] }
}
let dlvInit = ''
const deliveryChanged = computed(() => JSON.stringify(delivery.value) !== dlvInit)
async function saveDelivery() {
  dlvError.value = ''
  const body: Record<string, unknown> = {}
  if ((date.value || null) !== (props.order.desired_date ?? null)) {
    if (date.value) body.desired_date = date.value
    else body.clear_date = true
  }
  if (deliveryChanged.value) {
    if (!deliveryValid(delivery.value, org.value)) { dlvError.value = org.value ? 'Выберите адрес организации' : 'Укажите адрес доставки'; return }
    body.delivery = deliveryBody(delivery.value, org.value)
  }
  if (!Object.keys(body).length) { dlvOpen.value = false; return }
  dlvBusy.value = true
  try {
    const o = await api<Order>(`/orders/${props.order.id}/edit/delivery`, { method: 'POST', idem: dlvKey, body })
    emit('update', o)
    dlvOpen.value = false
    emit('note', can.value.delivery === 'request' ? 'Запрос отправлен менеджеру — он подтвердит изменения.' : 'Дата и доставка изменены.')
  } catch (e) { dlvError.value = (e as Error).message; dlvKey = newKey() } finally { dlvBusy.value = false }
}

// ── Отмена и отзыв запроса ───────────────────────────────
const busy = ref(false)
async function cancel() {
  const ask = can.value.cancel === 'request'
  if (!confirm(ask ? 'Попросить менеджера отменить заказ?' : 'Отменить заказ?')) return
  busy.value = true
  try {
    emit('update', await api<Order>(`/orders/${props.order.id}/cancel`, { method: 'POST', retry: true }))
    if (ask) emit('note', 'Запрос на отмену отправлен менеджеру.')
  } catch (e) { emit('note', (e as Error).message) } finally { busy.value = false }
}
async function withdraw() {
  if (!confirm('Отозвать запрос? Заказ останется как есть.')) return
  busy.value = true
  try { emit('update', await api<Order>(`/orders/${props.order.id}/change-request`, { method: 'DELETE', retry: true })) }
  catch (e) { emit('note', (e as Error).message) } finally { busy.value = false }
}
const withdrawn = computed(() => req.value?.status === 'rejected' && req.value.comment === 'Отозван клиентом')
</script>

<template>
  <div>
    <!-- Запрос на изменение: ждёт менеджера / решён -->
    <section v-if="req" class="card mt-4 p-4 text-sm"
      :class="req.status === 'pending' ? 'border border-amber-300 bg-amber-50/80 dark:border-amber-800/60 dark:bg-amber-900/20'
        : req.status === 'applied' ? 'border border-emerald-200 bg-emerald-50/70 dark:border-emerald-900/50 dark:bg-emerald-900/20' : ''">
      <div class="flex items-start gap-3">
        <span class="grid h-9 w-9 shrink-0 place-items-center rounded-full"
          :class="req.status === 'pending' ? 'bg-amber-200/70 text-amber-900 dark:bg-amber-800/50 dark:text-amber-100'
            : req.status === 'applied' ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200' : 'bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100'">
          <Icon :name="req.status === 'pending' ? 'clock' : req.status === 'applied' ? 'check' : 'x'" :size="18" />
        </span>
        <div class="min-w-0 flex-1">
          <p class="font-semibold">{{ req.status === 'pending' ? 'Запрос отправлен менеджеру' : req.status === 'applied' ? 'Менеджер внёс изменения'
            : withdrawn ? 'Вы отозвали запрос' : 'Менеджер не внёс изменения' }}</p>
          <ul class="mt-1 space-y-0.5 break-words">
            <li v-for="l in req.lines" :key="l" class="muted">{{ l }}</li>
          </ul>
          <p v-if="req.comment && !withdrawn" class="mt-1.5 break-words">Менеджер: «{{ req.comment }}»</p>
          <p v-if="req.status === 'pending'" class="mt-1.5 text-xs muted">Пока менеджер не подтвердит, заказ не меняется.</p>
        </div>
      </div>
      <button v-if="req.status === 'pending' && order.can_act !== false" class="btn-ghost mt-3 h-11 w-full text-sm" :disabled="busy" @click="withdraw">Отозвать запрос</button>
    </section>

    <!-- Что клиент может изменить сам -->
    <section v-if="anyAction" class="card mt-4 divide-y divide-wine-50 overflow-hidden dark:divide-night-line">
      <button v-if="itemsMode" type="button" class="flex min-h-[56px] w-full items-center gap-3 px-4 py-3 text-left transition active:bg-wine-50 dark:active:bg-night-line" @click="openItems">
        <Icon name="edit" :size="20" class="shrink-0 text-wine-700 dark:text-wine-300" />
        <span class="min-w-0 flex-1"><span class="block text-sm font-semibold">Изменить состав</span><span class="block text-xs muted">{{ modeHint(itemsMode) }}</span></span>
        <Icon name="chevron" :size="18" class="muted" />
      </button>
      <button v-if="can.delivery" type="button" class="flex min-h-[56px] w-full items-center gap-3 px-4 py-3 text-left transition active:bg-wine-50 dark:active:bg-night-line" @click="openDelivery">
        <Icon name="calendar" :size="20" class="shrink-0 text-wine-700 dark:text-wine-300" />
        <span class="min-w-0 flex-1"><span class="block text-sm font-semibold">Дата и доставка</span><span class="block text-xs muted">{{ modeHint(can.delivery) }}</span></span>
        <Icon name="chevron" :size="18" class="muted" />
      </button>
      <button v-if="can.cancel" type="button" class="flex min-h-[56px] w-full items-center gap-3 px-4 py-3 text-left text-red-700 transition active:bg-wine-50 dark:text-red-300 dark:active:bg-night-line" :disabled="busy" @click="cancel">
        <Icon name="x" :size="20" class="shrink-0" />
        <span class="min-w-0 flex-1"><span class="block text-sm font-semibold">{{ can.cancel === 'request' ? 'Попросить отменить заказ' : 'Отменить заказ' }}</span>
          <span class="block text-xs muted">{{ modeHint(can.cancel) }}</span></span>
      </button>
    </section>
    <p v-else-if="order.can && !closed && order.can_act !== false" class="mt-4 px-1 text-xs muted">Изменить заказ можно через менеджера — напишите в чат ниже.</p>

    <!-- Шторка: состав -->
    <BottomSheet :open="itemsOpen" title="Изменить состав" @close="itemsOpen = false">
      <p v-if="itemsMode === 'request'" class="mb-3 rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-100">
        Заказ уже у менеджера — изменения уйдут ему запросом и применятся после подтверждения.</p>
      <ul class="divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="d in drafts" :key="d.id" class="py-3" :class="d.qty === 0 ? 'opacity-60' : ''">
          <div class="flex items-center gap-3">
            <img v-if="d.image" :src="d.image" alt="" class="h-12 w-10 shrink-0 rounded-xl object-cover" loading="lazy" />
            <div v-else class="grid h-12 w-10 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="16" /></div>
            <div class="min-w-0 flex-1">
              <p class="line-clamp-2 break-words text-sm font-medium leading-snug" :class="d.qty === 0 ? 'line-through' : ''">{{ d.title }}</p>
              <p class="text-xs tabular-nums muted">{{ money(d.unit_price) }}<template v-if="d.qty !== d.qty0"> · было {{ d.qty0 }}</template></p>
            </div>
          </div>
          <div class="mt-2 flex items-center gap-2">
            <template v-if="d.fixed"><span class="rounded-full bg-wine-50 px-3 py-1.5 text-xs font-semibold dark:bg-night-line">{{ d.fixed }} · {{ d.qty }}</span></template>
            <template v-else-if="d.qty === 0">
              <span class="flex-1 text-sm muted">Будет убрана</span>
              <button type="button" class="btn-ghost h-11 px-4 text-sm" @click="d.qty = d.qty0"><Icon name="undo" :size="16" />Вернуть</button>
            </template>
            <template v-else>
              <QtyStepper :model-value="d.qty" :min="canRemove ? 1 : d.qty0" class="w-40" @update:model-value="setQty(d, $event)" />
              <span class="flex-1" />
              <button v-if="canRemove" type="button" class="grid h-11 w-11 place-items-center rounded-2xl text-red-700 active:bg-red-50 dark:text-red-300 dark:active:bg-red-900/30"
                aria-label="Убрать позицию" @click="d.qty = 0"><Icon name="trash" :size="20" /></button>
            </template>
          </div>
        </li>
        <li v-for="a in added" :key="'a' + a.product_id" class="py-3">
          <div class="flex items-center gap-3">
            <img v-if="a.image" :src="a.image" alt="" class="h-12 w-10 shrink-0 rounded-xl object-cover" loading="lazy" />
            <div v-else class="grid h-12 w-10 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="16" /></div>
            <div class="min-w-0 flex-1">
              <p class="line-clamp-2 break-words text-sm font-medium leading-snug">{{ a.title }}</p>
              <p class="text-xs tabular-nums"><span class="font-semibold text-emerald-700 dark:text-emerald-400">Новая</span><span class="muted"> · {{ a.unit_price != null ? money(a.unit_price) : 'цену назовёт менеджер' }}</span></p>
            </div>
          </div>
          <div class="mt-2 flex items-center gap-2">
            <QtyStepper :model-value="a.qty" :min="1" class="w-40" @update:model-value="setAddedQty(a, $event)" />
            <span class="flex-1" />
            <button type="button" class="grid h-11 w-11 place-items-center rounded-2xl text-red-700 active:bg-red-50 dark:text-red-300 dark:active:bg-red-900/30"
              aria-label="Не добавлять" @click="dropAdded(a)"><Icon name="trash" :size="20" /></button>
          </div>
        </li>
      </ul>

      <template v-if="canAdd">
        <button v-if="!adding" type="button" class="mt-2 flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-wine-200 text-sm font-semibold text-wine-700 dark:border-night-line dark:text-wine-200" @click="startAdding">
          <Icon name="plus" :size="18" />{{ order.kind === 'preorder' ? 'Добавить из каталога' : 'Добавить из прайса' }}</button>
        <div v-else class="mt-3">
          <label class="relative block">
            <Icon name="search" :size="18" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 muted" />
            <input v-model="search" type="search" enterkeyhint="search" class="input pl-10" maxlength="100" placeholder="Поиск: название, сорт, цвет" aria-label="Поиск товара" />
          </label>
          <p v-if="searching && !results.length" class="py-4 text-center text-sm muted">Ищем…</p>
          <p v-else-if="!searching && !results.length" class="py-4 text-center text-sm muted">Ничего не нашлось</p>
          <ul class="mt-1 divide-y divide-wine-50 dark:divide-night-line">
            <li v-for="p in results" :key="p.id" class="flex items-center gap-3 py-2">
              <img v-if="p.image?.thumb" :src="p.image.thumb" alt="" class="h-12 w-10 shrink-0 rounded-xl object-cover" loading="lazy" />
              <div v-else class="grid h-12 w-10 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="16" /></div>
              <div class="min-w-0 flex-1">
                <p class="line-clamp-2 break-words text-sm leading-snug">{{ p.title }}</p>
                <p class="text-xs tabular-nums muted">{{ priceOf(p) != null ? money(priceOf(p)) : 'цену назовёт менеджер' }}<template v-if="p.pack_qty && p.pack_qty > 1"> · по {{ p.pack_qty }} шт.</template></p>
              </div>
              <button type="button" class="grid h-11 min-w-[44px] shrink-0 place-items-center rounded-2xl px-2 text-sm font-semibold"
                :class="inOrder(p) ? 'bg-wine-700 text-white dark:bg-wine-600' : 'bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100'"
                :aria-label="`Добавить ${p.title}`" @click="addProduct(p)">
                <template v-if="inOrder(p)">+{{ inOrder(p)!.qty }}</template><Icon v-else name="plus" :size="18" />
              </button>
            </li>
          </ul>
        </div>
      </template>

      <div class="sticky bottom-0 -mx-5 mt-3 border-t border-wine-100 bg-cream px-5 pb-1 pt-3 dark:border-night-line dark:bg-night-card">
        <p v-if="dirty" class="mb-2 flex justify-between text-sm"><span class="muted">Примерно{{ order.discount_pct ? ', со скидкой' : '' }}</span>
          <span class="font-semibold tabular-nums">{{ money(Math.round(estimate * 100) / 100) }}</span></p>
        <p v-if="itemsError" class="mb-2 text-sm text-red-600">{{ itemsError }}</p>
        <button class="btn-primary w-full" :disabled="itemsBusy || !dirty" @click="saveItems">
          {{ itemsMode === 'request' ? 'Отправить менеджеру' : 'Сохранить' }}</button>
      </div>
    </BottomSheet>

    <!-- Шторка: дата и доставка -->
    <BottomSheet :open="dlvOpen" title="Дата и доставка" @close="dlvOpen = false">
      <p v-if="can.delivery === 'request'" class="mb-3 rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-100">
        Заказ уже у менеджера — изменения применятся после его подтверждения.</p>
      <p class="mb-2 text-xs font-medium muted">Желаемая дата</p>
      <div class="flex items-center gap-2">
        <input v-model="date" type="date" class="input min-w-0 flex-1" :min="today()" :max="maxDate()" aria-label="Желаемая дата" />
        <button v-if="date" type="button" class="btn-ghost h-12 shrink-0 px-4 text-sm" @click="date = ''">Без даты</button>
      </div>
      <p v-if="order.desired_date && date !== order.desired_date" class="mt-1 text-xs muted">Было: {{ dayMonth(order.desired_date) }}</p>
      <p class="mb-2 mt-5 text-xs font-medium muted">Как получить</p>
      <DeliveryPicker v-model="delivery" :points="points" :org="org" :new-address="!!auth.customer?.org?.owner" :can-save="!org" />
      <p v-if="dlvError" class="mt-3 text-sm text-red-600">{{ dlvError }}</p>
      <button class="btn-primary mt-5 w-full" :disabled="dlvBusy" @click="saveDelivery">{{ can.delivery === 'request' ? 'Отправить менеджеру' : 'Сохранить' }}</button>
    </BottomSheet>
  </div>
</template>
