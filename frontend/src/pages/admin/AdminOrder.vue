<script setup lang="ts">
import BackButton from '@/components/BackButton.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { adminApi, can, canManage, staffMe, type AdminOrder, type StaffMe } from '@/api/admin'
import { useRouter } from 'vue-router'
import { api, ApiError } from '@/api/client'
import { ITEM_STATUS, ORDER_STATUS, type OrderItem, type OrderStatus, type Product } from '@/api/types'
import { dateTime, dayMonth, money, packPrice, itemIcon } from '@/api/format'
import Icon from '@/components/Icon.vue'
import Avatar from '@/components/Avatar.vue'
import { callTo, telHref } from '@/composables/telegram'
import BottomSheet from '@/components/BottomSheet.vue'
import OrderChatCard from '@/components/admin/OrderChatCard.vue'
import OrderOrgCard from '@/components/admin/OrderOrgCard.vue'
import ChangeRequestCard from '@/components/admin/ChangeRequestCard.vue'
import { useLive } from '@/composables/live'
import DeliveryPicker from '@/components/DeliveryPicker.vue'
import { deliveryBody, deliveryIcon, deliveryPlace, deliveryValid } from '@/composables/delivery'
import type { CustomerPoint, DeliveryInput } from '@/api/types'

const props = defineProps<{ id: string }>()
const router = useRouter()
const me = ref<StaffMe | null>(null)
staffMe().then((m) => (me.value = m)).catch(() => {})
async function remove() {
  if (!o.value || !confirm(`Удалить заказ №${o.value.number} безвозвратно?\nОн исчезнет из CRM и отчётов. Номер повторно не используется.`)) return
  busy.value = true
  try { await adminApi(`/admin/orders/${props.id}`, { method: 'DELETE' }); router.replace('/admin/orders') }
  catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const o = ref<AdminOrder | null>(null)
const error = ref('')
const flash = ref('')
const busy = ref(false)

// Доставка: менеджер меняет способ и адрес, может добавить клиенту новую точку
const dlvOpen = ref(false)
const dlvBusy = ref(false)
const dlvErr = ref('')
const dlvPoints = ref<CustomerPoint[]>([])
const dlv = ref<DeliveryInput>({ type: 'internal' })
async function openDelivery() {
  const cur = o.value!.delivery
  dlv.value = { type: cur?.type ?? (undefined as unknown as DeliveryInput['type']), point_id: cur?.point_id ?? null,
    address: cur && !cur.point_id ? cur.address ?? '' : '', title: cur && !cur.point_id ? cur.title ?? '' : '',
    contact_name: cur && !cur.point_id ? cur.contact_name ?? '' : '', contact_phone: cur && !cur.point_id ? cur.contact_phone ?? '' : '', save: !!o.value!.customer_id }
  dlvErr.value = ''; dlvOpen.value = true
  if (o.value!.customer_id) {
    try { dlvPoints.value = (await adminApi<{ items: CustomerPoint[] }>(`/admin/customers/${o.value!.customer_id}/points`)).items } catch { dlvPoints.value = [] }
  }
}
async function saveDelivery() {
  if (!deliveryValid(dlv.value, !!o.value?.org)) { dlvErr.value = dlv.value.type ? 'Укажите адрес' : 'Выберите способ'; return }
  dlvBusy.value = true; dlvErr.value = ''
  try {
    o.value = await adminApi<AdminOrder>(`/admin/orders/${o.value!.id}/delivery`, { method: 'PUT', body: deliveryBody(dlv.value, !!o.value?.org) })
    dlvOpen.value = false
  } catch (e) { dlvErr.value = (e as Error).message } finally { dlvBusy.value = false }
}
async function load() {
  try { o.value = await adminApi<AdminOrder>(`/admin/orders/${props.id}`) } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
watch(() => props.id, load)
// Решения клиента, сообщения и действия коллег появляются без перезагрузки
const chatTick = ref(0)
useLive('/admin/events', true, (e) => {
  if (e.kind === 'reconnect') { if (!editing.value) load(); chatTick.value++; return }
  if (e.order_id !== Number(props.id)) return
  if (e.kind === 'message') { chatTick.value++; return }
  if (e.kind !== 'read' && !editing.value) load()
})

// ---- Позиция: наличие, замена, снять / вернуть
const act = ref<OrderItem | null>(null)
const actNote = ref('')
const repl = reactive({ q: '', found: [] as Product[], pick: null as Product | null, qty: 1, note: '' })
let rt: number | undefined
watch(() => repl.q, (v) => {
  clearTimeout(rt)
  rt = window.setTimeout(async () => {
    if (v.trim().length < 2) { repl.found = []; return }
    repl.found = (await api<{ items: Product[] }>('/catalog/products', { query: { q: v.trim(), limit: 15 } })).items
  }, 250)
})
const actTab = ref<'stock' | 'repl'>('stock')
function openItem(it: OrderItem) {
  act.value = it; actNote.value = it.status_note ?? ''; actTab.value = it.status === 'replace' ? 'repl' : 'stock'
  Object.assign(repl, { q: '', found: [], pick: null, qty: it.qty, note: '' })
}
const PROBLEMS = ['check', 'missing', 'quality', 'missort'] as const
async function itemDo(path: string, body: object | undefined, ok: string, method = 'POST') {
  const it = act.value!
  if (await run(() => adminApi(`/admin/orders/${props.id}/items/${it.id}/${path}`, { method, body }), ok)) { act.value = null; chatTick.value++ }
}
const markItem = (st: string) => itemDo('status', { status: st, note: actNote.value.trim() || null }, `«${act.value!.title}»: ${ITEM_STATUS[st as keyof typeof ITEM_STATUS].label.toLowerCase()}`, 'PUT')
const proposeItem = () => itemDo('replacement', { product_id: repl.pick!.id, qty: repl.qty, note: repl.note.trim() || null }, 'Замена предложена — клиенту ушло уведомление')
const removeItem = () => { if (confirm(`Убрать «${act.value!.title}» из заказа? Сумма пересчитается.`)) itemDo('remove', { note: actNote.value.trim() || null }, 'Позиция убрана') }
const restoreItem = () => itemDo('restore', undefined, 'Позиция возвращена в заказ')

async function run(fn: () => Promise<AdminOrder | unknown>, ok?: string) {
  busy.value = true; error.value = ''; flash.value = ''
  try {
    const r = await fn()
    if (r && typeof r === 'object' && 'number' in (r as object)) o.value = r as AdminOrder
    if (ok) flash.value = ok
    return true
  } catch (e) { error.value = (e as Error).message; return false } finally { busy.value = false }
}

// ---- Статус
const statusComment = ref('')
const MAIN_FLOW: OrderStatus[] = ['accepted', 'processing', 'awaiting', 'assembled', 'done']
const nextActions = computed(() => (o.value?.allowed ?? []).filter((s) => s !== 'cancelled').sort((a, b) => MAIN_FLOW.indexOf(a) - MAIN_FLOW.indexOf(b)))
async function setStatus(s: OrderStatus) {
  if (s === 'cancelled' && !confirm('Отменить заказ?')) return
  let force = false
  for (;;) {
    busy.value = true; error.value = ''
    try {
      const r = await adminApi<AdminOrder>(`/admin/orders/${props.id}/status`, { method: 'POST', retry: true, body: { status: s, comment: statusComment.value.trim() || null, force } })
      o.value = r
      flash.value = `Статус: ${ORDER_STATUS[s].label}`
      statusComment.value = ''
      return
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.data?.code === 'order_busy') {
        busy.value = false
        if (confirm(`${e.message}\n\nВсё равно перевести?`)) { force = true; continue }
        return
      }
      error.value = (e as Error).message
      return
    } finally { busy.value = false }
  }
}

// ---- Склад: сборку и отметки кладовщика видит только менеджер; клиент — после подтверждения
const whMarks = computed(() => (o.value?.items ?? []).filter((it) => it.wh_mark).length)
const whPicked = computed(() => (o.value?.items ?? []).filter((it) => it.status !== 'removed' && ((it.picked ?? 0) >= it.qty || it.wh_mark)).length)
const whTotal = computed(() => (o.value?.items ?? []).filter((it) => it.status !== 'removed').length)
async function whMark(it: OrderItem, action: 'publish' | 'dismiss', reduce = false) {
  if (action === 'publish' && !confirm(`Сообщить клиенту: «${it.title}» — ${(it.wh_mark_label || '').toLowerCase()}?`)) return
  await run(() => adminApi(`/admin/orders/${props.id}/items/${it.id}/wh-mark`, { method: 'POST', body: { action, reduce } }),
    action === 'publish' ? 'Клиент увидит отметку в заказе' : 'Отметка склада снята')
}
async function confirmAssembled() {
  if (whMarks.value && !confirm(`Есть отметки склада без решения: ${whMarks.value}. Всё равно подтвердить «Собран»?`)) return
  await setStatus('assembled')
}

// ---- Контакты
const editContact = ref(false)
const cf = reactive({ name: '', phone: '', company: '', comment: '', desired_date: '' })
function openContact() {
  const c = o.value!.contact
  Object.assign(cf, { name: c.name ?? '', phone: c.phone ?? '', company: c.company ?? '', comment: o.value!.comment ?? '', desired_date: o.value!.desired_date ?? '' })
  editContact.value = true
}
async function saveContact() {
  const ok = await run(() => adminApi(`/admin/orders/${props.id}`, { method: 'PATCH', body: {
    name: cf.name, phone: cf.phone, company: cf.company, comment: cf.comment,
    desired_date: cf.desired_date || null, clear_desired_date: !cf.desired_date,
  } }), 'Сохранено')
  if (ok) editContact.value = false
}

// ---- Состав
interface EditLine { id?: number; product_id?: number; title: string; qty: number; unit_price: number; orig_price: number; image: string | null }
const editing = ref(false)
const lines = ref<EditLine[]>([])
const editComment = ref('')
// Скидка на заказ (не больше потолка магазина, по умолчанию 15%); «и для клиента» — на его будущие заказы
const disc = reactive({ open: false, pct: 0, forCustomer: false })
function openDiscount() { Object.assign(disc, { open: true, pct: o.value?.discount_pct ?? 0, forCustomer: false }) }
async function saveDiscount() {
  const ok = await run(() => adminApi(`/admin/orders/${props.id}/discount`, { method: 'PUT', body: { discount_pct: Number(disc.pct) || 0, for_customer: disc.forCustomer } }), 'Скидка сохранена')
  if (ok) disc.open = false
}
function openEdit() {
  lines.value = (o.value!.items ?? []).map((it) => ({ id: it.id, title: it.title, qty: it.qty, unit_price: it.unit_price, orig_price: it.unit_price, image: it.image }))
  editComment.value = ''
  editing.value = true
}
const editTotal = computed(() => lines.value.reduce((a, l) => a + Math.round(l.unit_price * l.qty * 100), 0) / 100)
async function saveItems() {
  if (!lines.value.length) { error.value = 'В заказе должна остаться хотя бы одна позиция (или отмените заказ)'; return }
  const ok = await run(() => adminApi(`/admin/orders/${props.id}/items`, { method: 'PUT', body: {
    items: lines.value.map((l) => l.id
      ? { id: l.id, qty: l.qty, unit_price: l.unit_price !== l.orig_price ? l.unit_price : null }
      : { product_id: l.product_id, qty: l.qty, unit_price: l.unit_price !== l.orig_price ? l.unit_price : null }),
    comment: editComment.value.trim() || null,
  } }), 'Состав сохранён')
  if (ok) editing.value = false
}
// Добавление позиции — только из актуального прайса
const pick = ref(false)
const pq = ref('')
const found = ref<Product[]>([])
let pt: number | undefined
watch(pq, (v) => {
  clearTimeout(pt)
  pt = window.setTimeout(async () => {
    if (v.trim().length < 2) { found.value = []; return }
    found.value = (await api<{ items: Product[] }>('/catalog/products', { query: { q: v.trim(), limit: 20 } })).items
  }, 250)
})
function addProduct(p: Product) {
  const price = packPrice(p) ?? 0
  const ex = lines.value.find((l) => l.product_id === p.id)
  if (ex) ex.qty++
  else lines.value.push({ product_id: p.id, title: p.title, qty: 1, unit_price: price, orig_price: price, image: p.image?.thumb ?? null })
  pick.value = false; pq.value = ''
}

// ---- Заметки, уведомления
const note = ref('')
async function addNote() {
  if (!note.value.trim()) return
  if (await run(() => adminApi(`/admin/orders/${props.id}/notes`, { method: 'POST', body: { text: note.value } }))) note.value = ''
}
async function resend() {
  await run(() => adminApi(`/admin/orders/${props.id}/notify`, { method: 'POST' }), 'Уведомление поставлено в отправку')
  setTimeout(load, 2500)
}

// ---- Претензия
const resolveText = ref('')
async function resolveClaim() {
  if (await run(() => adminApi(`/admin/orders/${props.id}/claim/resolve`, { method: 'POST', body: { comment: resolveText.value.trim() } }), 'Претензия закрыта — клиент увидит это в чате')) {
    resolveText.value = ''; chatTick.value++
  }
}
// Чат на телефоне — на весь экран по кнопке (сам блок чата внизу страницы)
const chat = ref<InstanceType<typeof OrderChatCard> | null>(null)
const unread = computed(() => o.value?.unread ?? 0)
const step = (l: EditLine, d: number) => { l.qty = Math.max(1, Math.min(999, (Number(l.qty) || 1) + d)) }

// Телефон: вместо длинной простыни — вкладки «Состав», «Детали», «История» (на компьютере видно всё сразу).
// Статус, претензия и склад — над вкладками: это то, что требует действия.
type Tab = 'items' | 'info' | 'log'
const tab = ref<Tab>('items')
const tabCls = (t: Tab) => (tab.value === t ? '' : 'max-lg:hidden')
const statusSheet = ref(false)
const q = ref('')
const shownItems = computed(() => {
  const list = o.value?.items ?? []
  const t = q.value.trim().toLowerCase()
  return t ? list.filter((it) => it.title.toLowerCase().includes(t)) : list
})

const tgUrl = computed(() => o.value?.telegram?.username ? `https://t.me/${o.value.telegram.username}` : o.value?.telegram ? `tg://user?id=${o.value.telegram.id}` : null)
const waUrl = computed(() => o.value?.contact.phone ? `https://wa.me/${o.value.contact.phone.replace(/\D/g, '')}` : null)
const SOURCE: Record<string, string> = { admin: 'админка', telegram: 'Telegram', customer: 'клиент', system: 'система' }
const NOTIF: Record<string, string> = { order_new: 'Новый заказ', order_resend: 'Повторно', order_status: 'Смена статуса', order_client: 'Клиенту',
  order_items: 'Позиции', order_chat: 'Сообщение клиента' }
</script>

<template>
  <BackButton to="/admin/orders" label="Заказы" />
  <p v-if="error" class="mt-3 rounded-2xl bg-wine-50 p-3 text-sm font-medium text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>
  <p v-if="flash" class="mt-3 rounded-2xl bg-emerald-50 p-3 text-sm font-medium text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">{{ flash }}</p>

  <template v-if="o">
    <header class="mt-3 flex flex-wrap items-center gap-3">
      <h1 class="h-serif text-2xl sm:text-3xl">Заказ №{{ o.number }}</h1>
      <span class="rounded-full px-3 py-1 text-xs font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
      <span v-if="o.kind === 'preorder'" class="rounded-full bg-sky-100 px-3 py-1 text-xs font-semibold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">Предзаказ</span>
      <span class="text-sm muted">{{ dateTime(o.created_at) }}<template v-if="o.manager"> · 👤 {{ o.manager }}</template></span>
      <span v-if="o.rating" class="rounded-full px-2.5 py-1 text-xs font-bold" :class="o.rating <= 3 ? 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-200' : 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-100'"
        :title="o.rating_comment || 'Оценка клиента'">★ {{ o.rating }}/5</span>
    </header>

    <div class="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_380px] lg:mt-5">
      <!-- На телефоне обе колонки «растворяются» в одну сетку, чтобы во вкладке «Детали» поставить клиента первым -->
      <div class="max-lg:contents lg:space-y-4">
        <!-- Запрос клиента на изменение: применить / отклонить -->
        <ChangeRequestCard :order="o" @update="o = $event" />
        <!-- Претензия клиента -->
        <section v-if="o.claim_status === 'open'" class="card border border-amber-300 bg-amber-50/80 p-5 dark:border-amber-800/60 dark:bg-amber-900/20">
          <p class="flex items-center gap-2 font-semibold text-amber-900 dark:text-amber-100"><Icon name="alert" :size="18" />Открыта претензия клиента</p>
          <p class="mt-1 text-sm text-amber-900/80 dark:text-amber-100/80">Подробности и фото — в чате. Разберитесь с клиентом и закройте претензию: он увидит это в заказе.</p>
          <div class="mt-3 flex flex-col gap-2 sm:flex-row">
            <input v-model="resolveText" class="input h-10 text-sm" maxlength="500" placeholder="Как решили (увидит клиент): «вернули 10 шт. на баланс»" />
            <button class="btn-primary h-10 shrink-0 text-sm" :disabled="busy" @click="resolveClaim"><Icon name="check" :size="16" />Претензия решена</button>
          </div>
          <button class="mt-2 text-sm font-semibold text-amber-900 underline lg:hidden dark:text-amber-100" @click="chat?.open()">Открыть чат</button>
        </section>
        <section v-if="o.rating" class="card flex items-start gap-3 p-4">
          <span class="flex shrink-0 gap-0.5 pt-0.5 text-amber-500"><Icon v-for="n in 5" :key="n" name="star" :size="16" :class="n <= o.rating ? 'fill-current' : 'opacity-30'" /></span>
          <p class="min-w-0 text-sm">{{ o.rating_comment ? `«${o.rating_comment}»` : 'Клиент оценил заказ без комментария' }}<span class="block text-xs muted">Оценка клиента · {{ dateTime(o.rated_at!) }}</span></p>
        </section>
        <!-- Склад -->
        <section v-if="o.warehouse?.state === 'picked' && o.status !== 'assembled' && !['done', 'cancelled'].includes(o.status)"
          class="card border border-emerald-300 bg-emerald-50/80 p-5 dark:border-emerald-800/60 dark:bg-emerald-900/20">
          <p class="flex items-center gap-2 font-semibold text-emerald-900 dark:text-emerald-100"><Icon name="box" :size="18" />Собран на складе<template v-if="o.warehouse.by"> · {{ o.warehouse.by }}</template></p>
          <p class="mt-1 text-sm text-emerald-900/80 dark:text-emerald-100/80">{{ dateTime(o.warehouse.done_at!) }}<template v-if="whMarks"> · отметок склада без решения: {{ whMarks }} — они ниже в составе</template>. Клиент увидит «Собран» после подтверждения.</p>
          <button v-if="o.allowed?.includes('assembled')" class="btn-primary mt-3 h-11 w-full text-sm sm:w-auto" :disabled="busy" @click="confirmAssembled"><Icon name="check" :size="16" />Подтвердить «Собран»</button>
        </section>
        <section v-else-if="o.warehouse?.state === 'picking'" class="card flex items-center gap-3 p-4">
          <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="box" :size="20" /></span>
          <div class="min-w-0 flex-1">
            <p class="text-sm font-semibold">Собирается на складе<template v-if="o.warehouse.by"> · {{ o.warehouse.by }}</template></p>
            <div class="mt-1.5 h-1.5 overflow-hidden rounded-full bg-wine-50 dark:bg-night-line"><div class="h-full rounded-full bg-wine-600" :style="{ width: (whPicked / Math.max(1, whTotal)) * 100 + '%' }" /></div>
          </div>
          <span class="shrink-0 text-sm tabular-nums muted">{{ whPicked }} / {{ whTotal }}</span>
        </section>
        <!-- Тем, у кого есть доступ к складу (кладовщик, разработчик и т. п.): перейти к сборке этого заказа -->
        <RouterLink v-if="can(me, 'warehouse') && ['accepted', 'processing', 'awaiting', 'assembled'].includes(o.status)" :to="`/admin/warehouse/${o.id}`"
          class="card flex items-center gap-3 p-4 transition active:scale-[.99]">
          <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-700 text-white"><Icon name="box" :size="20" /></span>
          <span class="min-w-0 flex-1 text-sm font-semibold">{{ !o.warehouse?.state ? 'Начать сборку на складе' : 'Открыть сборку' }}</span>
          <Icon name="chevron" :size="18" class="shrink-0 muted" />
        </RouterLink>

        <!-- Статус -->
        <section v-if="nextActions.length || o.allowed?.includes('cancelled')" class="card p-4 sm:p-5">
          <p class="text-sm font-semibold">Изменить статус</p>
          <!-- Телефон: одна строка — следующий шаг и «Другой статус» (список, отмена и комментарий — в шторке) -->
          <div class="mt-3 flex gap-2 lg:hidden">
            <button v-if="nextActions[0]" class="btn-primary h-11 min-w-0 flex-1 px-3 text-sm" :disabled="busy" @click="setStatus(nextActions[0])">
              <Icon name="check" :size="16" class="shrink-0" /><span class="truncate">{{ ORDER_STATUS[nextActions[0]].label }}</span></button>
            <button v-if="nextActions.length > 1 || o.allowed?.includes('cancelled')" class="btn-ghost h-11 px-3 text-sm" :class="nextActions[0] ? 'shrink-0' : 'flex-1'" :disabled="busy" @click="statusSheet = true">
              Другой статус<Icon name="chevron" :size="14" class="rotate-90" /></button>
          </div>
          <div class="mt-3 hidden flex-wrap gap-2 lg:flex">
            <button v-for="s in nextActions" :key="s" class="btn h-10 px-4 text-sm" :class="s === nextActions[0] ? 'btn-primary' : 'btn-ghost'" :disabled="busy" @click="setStatus(s)">{{ ORDER_STATUS[s].label }}</button>
            <button v-if="o.allowed?.includes('cancelled')" class="btn h-10 px-4 text-sm text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line" :disabled="busy" @click="setStatus('cancelled')">Отменить заказ</button>
          </div>
          <input v-model="statusComment" class="input mt-3 hidden h-10 text-sm lg:block" maxlength="1000" placeholder="Комментарий к смене статуса (необязательно)" />
        </section>
        <BottomSheet :open="statusSheet" title="Статус заказа" @close="statusSheet = false">
          <div class="space-y-2 p-4">
            <button v-for="st in nextActions" :key="st" class="flex h-12 w-full items-center gap-3 rounded-2xl bg-wine-50/70 px-4 text-left font-semibold active:scale-[.99] dark:bg-night-line/60"
              :disabled="busy" @click="statusSheet = false; setStatus(st)">
              <span class="h-2.5 w-2.5 shrink-0 rounded-full" :class="ORDER_STATUS[st].cls" />{{ ORDER_STATUS[st].label }}</button>
            <input v-model="statusComment" class="input h-11 text-sm" maxlength="1000" placeholder="Комментарий к смене статуса (необязательно)" />
            <button v-if="o.allowed?.includes('cancelled')" class="flex h-12 w-full items-center justify-center rounded-2xl font-semibold text-red-700 active:bg-red-50 dark:text-red-300 dark:active:bg-red-900/20"
              :disabled="busy" @click="statusSheet = false; setStatus('cancelled')">Отменить заказ</button>
          </div>
        </BottomSheet>

        <!-- Вкладки (телефон) -->
        <nav class="sticky z-20 -mx-1 flex gap-1 rounded-2xl bg-cream/90 p-1 backdrop-blur dark:bg-night/90 lg:hidden" style="top: calc(max(12px, var(--safe-top)) + 58px)" role="tablist">
          <button v-for="t in ([['items', `Состав · ${o.positions}`], ['info', 'Детали'], ['log', 'История']] as [Tab, string][])" :key="t[0]" type="button" role="tab"
            class="h-10 flex-1 rounded-xl text-sm font-semibold transition" :aria-selected="tab === t[0]"
            :class="tab === t[0] ? 'bg-white text-wine-800 shadow-sm dark:bg-night-card dark:text-wine-100' : 'muted'" @click="tab = t[0]">{{ t[1] }}</button>
        </nav>

        <!-- Состав -->
        <section class="card p-4 sm:p-5" :class="tabCls('items')">
          <div class="flex items-center justify-between">
            <p class="text-sm font-semibold">Состав · {{ o.positions }} поз.</p>
            <button v-if="o.editable && !editing" class="inline-flex items-center gap-1 text-sm font-semibold text-wine-700 dark:text-wine-300" @click="openEdit"><Icon name="edit" :size="16" />Редактировать</button>
          </div>

          <template v-if="!editing">
            <label v-if="(o.items?.length ?? 0) > 12" class="relative mt-3 block">
              <Icon name="search" :size="16" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 muted" />
              <input v-model="q" type="search" class="input h-10 pl-9 text-sm" placeholder="Найти в составе" />
            </label>
            <p v-if="q && !shownItems.length" class="mt-3 text-center text-sm muted">Ничего не нашлось</p>
            <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
              <li v-for="(it, i) in shownItems" :key="it.id" class="flex items-center gap-3 py-2.5" :class="[it.status === 'removed' ? 'opacity-55' : '', o.editable ? 'cursor-pointer active:bg-wine-50/60 dark:active:bg-night-line/40' : '']"
                @click="o.editable && openItem(it)">
                <span class="hidden w-5 text-right text-xs tabular-nums muted sm:block">{{ i + 1 }}</span>
                <img v-if="it.image" :src="it.image" alt="" class="h-12 w-10 shrink-0 rounded-xl object-cover" loading="lazy" />
                <div class="min-w-0 flex-1">
                  <p class="line-clamp-2 text-sm font-medium leading-snug" :class="it.status === 'removed' ? 'line-through' : ''">{{ it.title }}</p>
                  <p v-if="!it.product_id && !it.image && !+it.unit_price" class="text-xs muted">
                    <span class="mr-1 rounded-md bg-sky-100 px-1.5 py-0.5 text-[10px] font-bold uppercase text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">своя</span>{{ it.qty }} {{ it.price_unit === 'piece' ? 'шт.' : 'упак.' }} · цена — через «Редактировать»</p>
                  <p v-else class="text-xs tabular-nums muted">{{ it.qty }} × {{ money(it.unit_price) }}<template v-if="it.pack_qty && it.pack_qty > 1"> · {{ it.qty * it.pack_qty }} шт.</template></p>
                  <p v-if="it.status && it.status !== 'ok'" class="mt-1 inline-block rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="ITEM_STATUS[it.status].cls">
                    {{ ITEM_STATUS[it.status].label }}<template v-if="it.status === 'replace' && it.replacement"> → «{{ it.replacement.title }}», ждём клиента</template><template v-if="it.status === 'replaced' && it.replacement?.original_title"> · было «{{ it.replacement.original_title }}»</template><template v-if="it.status_note && !['replace', 'replaced'].includes(it.status)"> · {{ it.status_note }}</template>
                  </p>
                  <div v-if="it.wh_mark" class="mt-1.5 rounded-xl bg-amber-50 p-2 text-xs dark:bg-amber-900/25" @click.stop>
                    <p class="font-semibold text-amber-900 dark:text-amber-100">Склад: {{ it.wh_mark_label }}<template v-if="it.wh_mark === 'short'"> — {{ it.wh_qty }} из {{ it.qty }} уп.</template><span class="font-normal"> · клиент пока не видит</span></p>
                    <p v-if="it.wh_note" class="text-amber-900/80 dark:text-amber-100/80">{{ it.wh_note }}</p>
                    <div class="mt-1.5 flex flex-wrap gap-1.5">
                      <template v-if="it.wh_mark === 'short'">
                        <button class="rounded-lg bg-amber-600 px-2.5 py-1.5 font-semibold text-white" :disabled="busy" @click="whMark(it, 'publish', true)">Уменьшить до {{ it.wh_qty }} уп.</button>
                        <button class="rounded-lg bg-white px-2.5 py-1.5 font-semibold text-amber-900 dark:bg-night-card dark:text-amber-100" :disabled="busy" @click="whMark(it, 'publish', false)">Оставить количество</button>
                      </template>
                      <button v-else class="rounded-lg bg-amber-600 px-2.5 py-1.5 font-semibold text-white" :disabled="busy" @click="whMark(it, 'publish')">Сообщить клиенту</button>
                      <button class="rounded-lg bg-white px-2.5 py-1.5 font-semibold text-amber-900 dark:bg-night-card dark:text-amber-100" :disabled="busy" @click="whMark(it, 'dismiss')">Не проблема</button>
                    </div>
                  </div>
                  <p v-else-if="o.warehouse?.state && (it.picked ?? 0) >= it.qty && it.status !== 'removed'" class="mt-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-400">✓ взято на складе</p>
                </div>
                <p class="shrink-0 text-sm font-semibold tabular-nums" :class="it.status === 'removed' ? 'line-through' : ''">{{ money(it.line_total) }}</p>
                <button v-if="o.editable" class="-mr-2 grid h-9 w-9 shrink-0 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Наличие, замена, убрать" @click.stop="openItem(it)"><Icon name="more" :size="18" /></button>
              </li>
            </ul>
            <div class="mt-2 space-y-1.5 border-t border-wine-100 pt-3 dark:border-night-line">
              <p v-if="o.discount_pct" class="flex justify-between text-sm"><span class="muted">Сумма</span><span class="tabular-nums">{{ money(o.subtotal ?? o.total) }}</span></p>
              <div class="flex items-center justify-between gap-3 text-sm">
                <button v-if="o.editable && !disc.open" class="inline-flex items-center gap-1 font-semibold text-wine-700 dark:text-wine-300" @click="openDiscount">
                  <Icon name="edit" :size="14" />{{ o.discount_pct ? `Скидка ${o.discount_pct}%` : 'Сделать скидку' }}</button>
                <span v-else-if="o.discount_pct" class="text-emerald-700 dark:text-emerald-400">Скидка {{ o.discount_pct }}%</span>
                <span v-if="o.discount_pct && !disc.open" class="tabular-nums text-emerald-700 dark:text-emerald-400">−{{ money((o.subtotal ?? o.total) - o.total) }}</span>
              </div>
              <form v-if="disc.open" class="rounded-2xl bg-wine-50/70 p-3 dark:bg-night-line/60" @submit.prevent="saveDiscount">
                <div class="flex items-center gap-2">
                  <label class="relative w-28 shrink-0"><input v-model.number="disc.pct" type="number" inputmode="decimal" min="0" max="15" step="0.5" class="input h-10 pr-8 text-right" /><span class="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-sm muted">%</span></label>
                  <button class="btn-primary h-10 flex-1 px-3 text-sm" :disabled="busy">Применить</button>
                  <button type="button" class="btn-ghost h-10 w-10 shrink-0 p-0" aria-label="Отмена" @click="disc.open = false"><Icon name="x" :size="16" /></button>
                </div>
                <label class="mt-2 flex items-center gap-2 text-xs"><input v-model="disc.forCustomer" type="checkbox" class="h-4 w-4 accent-wine-700" />И для следующих заказов этого клиента</label>
              </form>
              <p class="flex items-baseline justify-between"><span class="text-sm muted">Итого</span><span class="text-2xl font-bold tabular-nums">{{ money(o.total) }}</span></p>
            </div>
            <p v-if="o.editable" class="mt-1 text-xs muted lg:hidden">Нажмите на позицию: нет в наличии, замена, убрать</p>
          </template>

          <template v-else>
            <ul class="mt-3 space-y-2">
              <li v-for="(l, i) in lines" :key="l.id ?? `n${l.product_id}`" class="rounded-2xl bg-wine-50/60 p-3 dark:bg-night-line/50">
                <div class="flex items-start gap-2">
                  <p class="min-w-0 flex-1 text-sm font-medium leading-snug">{{ l.title }}<span v-if="!l.id" class="ml-1 rounded-full bg-emerald-100 px-1.5 text-[10px] font-bold uppercase text-emerald-800">новая</span></p>
                  <button class="-mr-1 -mt-1 grid h-9 w-9 shrink-0 place-items-center rounded-full muted hover:bg-white dark:hover:bg-night-card" aria-label="Удалить позицию" @click="lines.splice(i, 1)"><Icon name="trash" :size="16" /></button>
                </div>
                <div class="mt-2 grid grid-cols-[auto_minmax(0,1fr)] items-end gap-2 sm:grid-cols-[auto_9rem_minmax(0,1fr)]">
                  <div>
                    <span class="mb-1 block text-[11px] muted">Упаковок</span>
                    <div class="flex h-10 items-center rounded-xl bg-white dark:bg-night-card">
                      <button type="button" class="grid h-10 w-10 place-items-center" aria-label="Меньше" @click="step(l, -1)"><Icon name="minus" :size="16" /></button>
                      <input v-model.number="l.qty" type="number" inputmode="numeric" min="1" max="999" class="h-10 w-12 bg-transparent text-center text-sm font-semibold tabular-nums outline-none" aria-label="Количество" />
                      <button type="button" class="grid h-10 w-10 place-items-center" aria-label="Больше" @click="step(l, 1)"><Icon name="plus" :size="16" /></button>
                    </div>
                  </div>
                  <label class="min-w-0">
                    <span class="mb-1 block text-[11px] muted">Цена за уп., ₽<template v-if="l.unit_price !== l.orig_price"> · была {{ money(l.orig_price) }}</template></span>
                    <input v-model.number="l.unit_price" type="number" inputmode="decimal" min="0" step="0.01" class="input h-10 px-3 text-sm tabular-nums" :class="l.unit_price !== l.orig_price ? '!border-amber-400' : ''" />
                  </label>
                  <p class="col-span-2 text-right text-sm font-semibold tabular-nums sm:col-span-1 sm:pb-2.5">{{ money(Math.round(l.unit_price * l.qty * 100) / 100) }}</p>
                </div>
              </li>
            </ul>
            <button class="btn-ghost mt-3 h-10 text-sm" @click="pick = true"><Icon name="plus" :size="16" />Добавить из прайса</button>
            <input v-model="editComment" class="input mt-3 h-10 text-sm" maxlength="500" placeholder="Причина изменения (попадёт в историю)" />
            <div class="hide-on-kb fixed inset-x-0 z-40 border-t border-wine-100 bg-white/95 px-4 py-3 backdrop-blur-xl dark:border-night-line dark:bg-night-card/95 lg:static lg:mt-3 lg:border-0 lg:bg-transparent lg:p-0 lg:backdrop-blur-none"
              :style="{ bottom: 'calc(64px + var(--safe-bottom))' }">
              <div class="flex items-center gap-2">
                <span class="mr-auto text-sm leading-tight"><span class="whitespace-nowrap">Сумма: <b class="tabular-nums">{{ money(editTotal) }}</b></span><span class="block text-xs muted sm:inline"> (было {{ money(o.total) }})</span></span>
                <button class="btn-ghost h-10 px-4 text-sm" @click="editing = false">Отмена</button>
                <button class="btn-primary h-10 px-4 text-sm" :disabled="busy" @click="saveItems">Сохранить</button>
              </div>
            </div>
            <div class="h-16 lg:hidden" />
          </template>
        </section>

        <!-- Заметки -->
        <section class="card p-4 max-lg:order-4 sm:p-5" :class="tabCls('info')">
          <p class="text-sm font-semibold">Внутренние комментарии <span class="font-normal muted">— клиент их не видит</span></p>
          <ul class="mt-3 space-y-2">
            <li v-for="n in o.notes" :key="n.id" class="rounded-2xl bg-amber-50 p-3 text-sm dark:bg-amber-900/20">
              <p class="whitespace-pre-line">{{ n.text }}</p>
              <p class="mt-1 text-xs muted">{{ n.by }} · {{ dateTime(n.at) }}</p>
            </li>
          </ul>
          <form class="mt-3 flex gap-2" @submit.prevent="addNote">
            <input v-model="note" class="input h-10 text-sm" maxlength="4000" placeholder="Добавить комментарий" />
            <button class="btn-primary h-10 px-4 text-sm" :disabled="busy || !note.trim()">Добавить</button>
          </form>
        </section>
      </div>

      <aside class="max-lg:contents lg:space-y-4">
        <OrderChatCard ref="chat" class="max-lg:order-3" :class="tabCls('info')" :order-id="o.id" :number="o.number" :status="o.status" :customer-id="o.customer_id" :customer-name="o.contact.name" :tick="chatTick" :unread="o.unread" @read="load"
          :org-id="o.org?.id" :org-owner-id="o.org?.owner_id" />
        <OrderOrgCard v-if="o.org" class="max-lg:order-3" :class="tabCls('info')" :order="o" @changed="(v) => { if (o?.org) o.org.chat_in_common = v }" />
        <!-- Клиент -->
        <!-- Доставка -->
        <section class="card p-4 max-lg:order-2 sm:p-5" :class="tabCls('info')">
          <div class="flex items-center justify-between gap-2">
            <p class="text-sm font-semibold">Получение</p>
            <button v-if="!['done', 'cancelled'].includes(o.status)" class="inline-flex shrink-0 items-center gap-1 text-sm font-semibold text-wine-700 dark:text-wine-300" @click="openDelivery">
              <Icon name="edit" :size="16" />{{ o.delivery ? 'Изменить' : 'Указать' }}</button>
          </div>
          <div v-if="o.delivery" class="mt-2 flex items-start gap-3">
            <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon :name="deliveryIcon(o.delivery.type)" :size="20" /></span>
            <div class="min-w-0 flex-1 text-sm">
              <p class="font-semibold">{{ o.delivery.type_label }}</p>
              <p v-if="deliveryPlace(o.delivery)" class="break-words">{{ deliveryPlace(o.delivery) }}</p>
              <p v-if="o.delivery.contact_name || o.delivery.contact_phone" class="mt-0.5 text-xs muted">Принимает: {{ o.delivery.contact_name }}
                <a v-if="o.delivery.contact_phone" :href="telHref(o.delivery.contact_phone)" class="font-semibold text-wine-700 tabular-nums dark:text-wine-300" @click="callTo($event, o.delivery.contact_phone)">{{ o.delivery.contact_phone }}</a></p>
              <p v-if="o.delivery.note" class="mt-0.5 text-xs muted">{{ o.delivery.note }}</p>
            </div>
          </div>
          <p v-else class="mt-1 text-sm muted">Способ не указан</p>
        </section>
        <BottomSheet :open="dlvOpen" title="Получение заказа" @close="dlvOpen = false">
          <div class="space-y-4 p-4">
            <DeliveryPicker v-model="dlv" :points="dlvPoints" :can-save="!!o.customer_id && !o.org" :org="!!o.org" save-label="Сохранить в адреса клиента" />
            <p v-if="dlvErr" class="text-sm text-wine-600 dark:text-wine-300">{{ dlvErr }}</p>
            <button class="btn-primary h-12 w-full" :disabled="dlvBusy" @click="saveDelivery">Сохранить</button>
          </div>
        </BottomSheet>

        <section class="card p-4 max-lg:order-1 sm:p-5" :class="tabCls('info')">
          <div class="flex items-center justify-between gap-2">
            <p class="text-sm font-semibold">Клиент</p>
            <button v-if="o.editable" class="inline-flex shrink-0
           items-center gap-1 text-sm font-semibold text-wine-700 dark:text-wine-300" @click="openContact"><Icon name="edit" :size="16" />Изменить</button>
          </div>
          <div>
          <div class="mt-2 flex items-center gap-3">
            <Avatar :name="o.contact.name" :src="o.customer?.avatar" :id="o.customer_id ?? 0" :size="44" />
            <div class="min-w-0"><p class="truncate text-lg font-semibold">{{ o.contact.name }}</p>
              <p v-if="o.contact.company" class="truncate text-sm muted">{{ o.contact.company }}</p></div>
          </div>
          <dl class="mt-3 space-y-1 text-sm">
            <div v-if="o.contact.phone" class="flex gap-2"><dt class="w-20 muted">Телефон</dt><dd class="tabular-nums">{{ o.contact.phone }}</dd></div>
            <div v-if="o.telegram" class="flex gap-2"><dt class="w-20 muted">Telegram</dt><dd>{{ o.telegram.username ? '@' + o.telegram.username : `ID ${o.telegram.id}` }}</dd></div>
            <div v-if="o.contact.email" class="flex gap-2"><dt class="w-20 muted">Email</dt><dd class="break-all">{{ o.contact.email }}</dd></div>
            <div v-if="o.desired_date" class="flex gap-2"><dt class="w-20 muted">Получение</dt><dd class="font-semibold">{{ dayMonth(o.desired_date) }}</dd></div>
          </dl>
          <p v-if="o.comment" class="mt-3 whitespace-pre-line rounded-2xl bg-wine-50 p-3 text-sm dark:bg-night-line">«{{ o.comment }}»</p>
          <div class="mt-4 grid grid-cols-2 gap-2">
            <a v-if="o.contact.phone" :href="telHref(o.contact.phone)" @click="callTo($event, o.contact.phone)" class="btn-primary h-10 text-sm"><Icon name="phone" :size="16" />Позвонить</a>
            <a v-if="tgUrl" :href="tgUrl" target="_blank" rel="noopener" class="btn-ghost h-10 text-sm"><Icon name="send" :size="16" />Telegram</a>
            <a v-if="o.max?.username" :href="`https://max.ru/${o.max.username}`" target="_blank" rel="noopener" class="btn-ghost h-10 text-sm">MAX</a>
            <a v-if="waUrl" :href="waUrl" target="_blank" rel="noopener" class="btn-ghost h-10 text-sm">WhatsApp</a>
            <a v-if="o.contact.email" :href="`mailto:${o.contact.email}?subject=${encodeURIComponent('Заказ №' + o.number)}`" class="btn-ghost h-10 text-sm"><Icon name="mail" :size="16" />Письмо</a>
          </div>
          <RouterLink v-if="o.customer" :to="`/admin/customers/${o.customer.id}`" class="mt-4 flex items-center justify-between rounded-2xl bg-wine-50/60 px-4 py-3 text-sm dark:bg-night-line/50">
            <span>Карточка клиента · {{ o.customer.orders }} заказ. на {{ money(o.customer.spent) }}</span><Icon name="chevron" :size="16" />
          </RouterLink>
          </div>
        </section>

        <!-- История -->
        <section class="card p-4 max-lg:order-5 sm:p-5" :class="tabCls('log')">
          <p class="text-sm font-semibold">История</p>
          <div>
          <ol class="mt-3 space-y-3 border-l-2 border-wine-100 pl-4 dark:border-night-line">
            <li v-for="(h, i) in [...(o.history ?? [])].reverse()" :key="i" class="relative text-sm">
              <span class="absolute -left-[1.4rem] top-1.5 h-2.5 w-2.5 rounded-full" :class="i === 0 ? 'bg-wine-600' : 'bg-wine-200 dark:bg-night-line'" />
              <p v-if="h.from === h.to" class="font-medium">{{ h.comment }}</p>
              <p v-else class="font-medium">{{ h.from ? `${ORDER_STATUS[h.from].label} → ` : 'Создан · ' }}{{ ORDER_STATUS[h.to].label }}</p>
              <p v-if="h.comment && h.from !== h.to" class="text-xs">{{ h.comment }}</p>
              <p class="text-xs muted">{{ dateTime(h.at) }} · {{ h.by || SOURCE[h.source] || h.source }}</p>
            </li>
          </ol>
          </div>
        </section>

        <!-- Уведомления -->
        <section class="card p-4 max-lg:order-5 sm:p-5" :class="tabCls('log')">
          <div class="flex items-center justify-between gap-2">
            <p class="text-sm font-semibold">Уведомления</p>
            <button class="inline-flex shrink-0 items-center gap-1 text-sm font-semibold text-wine-700 dark:text-wine-300" :disabled="busy" @click="resend"><Icon name="refresh" :size="16" /><span class="hidden sm:inline">Отправить повторно</span><span class="sm:hidden">Повторить</span></button>
          </div>
          <div>
          <p v-if="!o.notifications?.length" class="mt-2 text-sm muted">Уведомлений не было. Проверьте настройки бота и получателей в разделе «Настройки».</p>
          <ul class="mt-2 space-y-1.5 text-xs">
            <li v-for="(n, i) in o.notifications" :key="i" class="flex items-start gap-2">
              <span class="mt-1 h-2 w-2 shrink-0 rounded-full" :class="n.status === 'sent' ? 'bg-emerald-500' : n.status === 'failed' ? 'bg-red-500' : 'bg-amber-400'" />
              <span class="flex-1">{{ NOTIF[n.kind] ?? n.kind }} → {{ n.recipient }} · {{ dateTime(n.at) }}<span v-if="n.error" class="block text-red-700 dark:text-red-300">{{ n.error }}</span></span>
            </li>
          </ul>
          </div>
        </section>
      </aside>
    </div>

    <!-- удаление — в конце страницы (на телефоне — во вкладке «Детали»), чтобы не нажать случайно -->
    <div v-if="canManage(me)" class="mt-8 flex justify-center border-t border-wine-100 pt-5 dark:border-night-line lg:justify-end" :class="tabCls('info')">
      <button class="btn h-10 gap-1.5 px-4 text-sm text-red-600 hover:bg-red-50 dark:text-red-300 dark:hover:bg-red-900/20" :disabled="busy" @click="remove"><Icon name="trash" :size="16" />Удалить заказ</button>
    </div>

    <div class="h-20 lg:hidden" aria-hidden="true" /><!-- место под круглую кнопку чата -->
    <!-- Телефон: чат всегда под рукой -->
    <button v-if="!editing" class="hide-on-kb fixed right-4 z-30 grid h-14 w-14 place-items-center rounded-full bg-wine-700 text-white shadow-lift lg:hidden"
      :style="{ bottom: 'calc(64px + var(--safe-bottom) + 16px)' }" aria-label="Чат с клиентом" @click="chat?.open()">
      <Icon name="chat" :size="24" />
      <span v-if="unread" class="absolute -right-1 -top-1 grid h-6 min-w-6 place-items-center rounded-full bg-amber-500 px-1 text-xs font-bold">{{ unread }}</span>
    </button>

    <BottomSheet :open="!!act" :title="act ? act.title : ''" @close="act = null">
      <template v-if="act">
        <p class="text-sm muted">{{ act.qty }} × {{ money(act.unit_price) }} · сейчас: <b>{{ ITEM_STATUS[act.status ?? 'ok'].label }}</b></p>
        <!-- Две вкладки вместо длинной простыни: на телефоне с клавиатурой видно всё нужное -->
        <div data-sheet-pin class="sticky top-0 z-10 -mx-5 mt-3 bg-cream px-5 pb-3 dark:bg-night-card">
          <div class="grid grid-cols-2 gap-1 rounded-2xl bg-wine-50 p-1 dark:bg-night-line" role="tablist">
            <button v-for="t in ([['stock', 'Наличие'], ['repl', 'Замена']] as const)" :key="t[0]" role="tab" :aria-selected="actTab === t[0]"
              class="h-10 rounded-xl text-sm font-semibold transition" :class="actTab === t[0] ? 'bg-white text-wine-800 shadow-sm dark:bg-night-card dark:text-wine-50' : 'muted'"
              @click="actTab = t[0]">{{ t[1] }}</button>
          </div>
          <!-- Поиск замены закреплён под вкладками: при клавиатуре видно и поле, и результаты -->
          <label v-if="actTab === 'repl' && !repl.pick" class="relative mt-3 block">
            <Icon name="search" :size="18" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 muted" />
            <input v-model="repl.q" type="search" enterkeyhint="search" autocomplete="off" class="input h-11 pl-10 text-sm" placeholder="Чем заменить: сорт, длина, цвет" />
          </label>
        </div>

        <template v-if="actTab === 'stock'">
          <div class="grid grid-cols-2 gap-2">
            <button v-for="st in PROBLEMS" :key="st" class="btn-ghost h-12 px-2 text-sm leading-tight" :class="act.status === st ? '!bg-wine-700 !text-white' : ''" :disabled="busy" @click="markItem(st)">{{ ITEM_STATUS[st].label }}</button>
          </div>
          <input v-model="actNote" class="input mt-3 h-11 text-sm" maxlength="500" enterkeyhint="done" placeholder="Пояснение: «приедет в среду», «только 60 см»" />
          <p class="mt-1.5 text-xs muted">Пояснение увидит клиент. Сначала напишите его, потом нажмите статус.</p>
          <div class="mt-5 grid grid-cols-1 gap-2 border-t border-wine-100 pt-4 dark:border-night-line">
            <button v-if="act.status && act.status !== 'ok'" class="btn-ghost h-11 text-sm" :disabled="busy" @click="restoreItem">{{ act.status === 'replaced' ? 'Вернуть исходный товар' : 'Вернуть «в заказе»' }}</button>
            <button v-if="act.status !== 'removed'" class="btn h-11 text-sm text-red-700 hover:bg-red-50 dark:text-red-300 dark:hover:bg-night-line" :disabled="busy" @click="removeItem"><Icon name="trash" :size="16" />Убрать из заказа</button>
          </div>
        </template>

        <template v-else>
          <template v-if="!repl.pick">
            <ul class="mt-1 divide-y divide-wine-50 dark:divide-night-line">
              <li v-for="p in repl.found" :key="p.id">
                <button class="flex w-full items-center gap-3 py-2.5 text-left active:bg-wine-50/60" @click="repl.pick = p; ($event.currentTarget as HTMLElement).blur()">
                  <img v-if="p.image?.thumb" :src="p.image.thumb" alt="" class="h-11 w-11 shrink-0 rounded-xl object-cover" />
                  <span v-else class="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="16" /></span>
                  <span class="min-w-0 flex-1 text-sm leading-snug">{{ p.title }}</span><span class="shrink-0 text-sm font-semibold tabular-nums">{{ money(packPrice(p)) }}</span>
                </button>
              </li>
            </ul>
            <p v-if="repl.q.trim().length < 2" class="py-6 text-center text-sm muted">Начните вводить название — покажем позиции из актуального прайса</p>
            <p v-else-if="!repl.found.length" class="py-6 text-center text-sm muted">Ничего не нашлось</p>
          </template>
          <div v-else class="rounded-2xl bg-wine-50/60 p-3 dark:bg-night-line">
            <div class="flex items-start gap-3">
              <img v-if="repl.pick.image?.thumb" :src="repl.pick.image.thumb" alt="" class="h-12 w-12 shrink-0 rounded-xl object-cover" />
              <p class="min-w-0 flex-1 text-sm font-medium leading-snug">{{ repl.pick.title }}</p>
              <button class="shrink-0 text-sm font-semibold text-wine-700 dark:text-wine-300" @click="repl.pick = null">Другой</button>
            </div>
            <div class="mt-3 flex items-center gap-2">
              <div class="flex h-11 items-center rounded-xl bg-white dark:bg-night-card">
                <button type="button" class="grid h-11 w-11 place-items-center" aria-label="Меньше" @click="repl.qty = Math.max(1, repl.qty - 1)"><Icon name="minus" :size="16" /></button>
                <input v-model.number="repl.qty" type="number" inputmode="numeric" min="1" max="999" class="h-11 w-12 bg-transparent text-center font-semibold tabular-nums outline-none" aria-label="Количество" />
                <button type="button" class="grid h-11 w-11 place-items-center" aria-label="Больше" @click="repl.qty = Math.min(999, repl.qty + 1)"><Icon name="plus" :size="16" /></button>
              </div>
              <span class="ml-auto text-base font-semibold tabular-nums">{{ money((packPrice(repl.pick) ?? 0) * repl.qty) }}</span>
            </div>
            <input v-model="repl.note" class="input mt-3 h-11 text-sm" maxlength="500" enterkeyhint="done" placeholder="Комментарий клиенту (необязательно)" />
            <button class="btn-primary mt-3 h-12 w-full text-sm" :disabled="busy || repl.qty < 1" @click="proposeItem">Предложить замену клиенту</button>
          </div>
        </template>
      </template>
    </BottomSheet>

    <BottomSheet :open="editContact" title="Контакты и детали" @close="editContact = false">
      <form class="space-y-3" @submit.prevent="saveContact">
        <input v-model="cf.name" class="input" placeholder="Имя" required maxlength="200" />
        <input v-model="cf.phone" class="input" type="tel" placeholder="Телефон" maxlength="32" />
        <input v-model="cf.company" class="input" placeholder="Компания" maxlength="200" />
        <label class="block"><span class="mb-1 block text-xs muted">Желаемая дата получения</span><input v-model="cf.desired_date" type="date" class="input min-w-0 appearance-none" /></label>
        <textarea v-model="cf.comment" class="input h-24 resize-none py-3" placeholder="Комментарий клиента" maxlength="2000" />
        <button class="btn-primary w-full" :disabled="busy">Сохранить</button>
      </form>
    </BottomSheet>

    <BottomSheet :open="pick" title="Добавить из прайса" @close="pick = false">
      <input v-model="pq" class="input" placeholder="Название, сорт, длина…" autofocus />
      <ul class="mt-3 divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="p in found" :key="p.id">
          <button class="flex w-full items-center gap-3 py-2.5 text-left" @click="addProduct(p)">
            <img v-if="p.image?.thumb" :src="p.image.thumb" alt="" class="h-12 w-10 rounded-xl object-cover" />
            <span class="flex-1 text-sm font-medium">{{ p.title }}</span>
            <span class="text-sm tabular-nums">{{ money(packPrice(p)) }}</span>
          </button>
        </li>
      </ul>
      <p v-if="pq.length >= 2 && !found.length" class="py-6 text-center text-sm muted">Ничего не найдено в актуальном прайсе</p>
    </BottomSheet>
  </template>
</template>
