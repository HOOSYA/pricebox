<script setup lang="ts">
import { shrinkImage, uploadWithRetry } from '@/composables/image'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'
import { sendError, useDraft, useSendKey } from '@/composables/draft'
import { ORDER_STATUS, type ChatMessage, type ChatOrder, type Photo } from '@/api/types'
import { useLive } from '@/composables/live'
import Icon from '@/components/Icon.vue'
import QuickReplies from '@/components/admin/QuickReplies.vue'
import AttachButton from '@/components/AttachButton.vue'

/** Общий чат клиента и магазина — один диалог на клиента.
 *  Сообщение может быть «по заказу №…»: выбор над полем ввода; подряд идущие сообщения одного заказа
 *  объединяются под общей меткой. focusOrder — открыт из карточки заказа: его сообщения ярче остальных.
 *  staff — от имени менеджера (customerId обязателен); иначе — клиент о себе. */
const props = defineProps<{
  staff?: boolean; customerId?: number; orders?: ChatOrder[]; defaultOrder?: number | null; focusOrder?: number | null
  placeholder?: string
  /** Имя клиента — для подстановки в быстрые ответы ({имя}) */
  clientName?: string | null
  /** Чаты ИП: thread задан — 0 общий чат организации, иначе id заказа (ветка). orgId — для фильтра событий,
   *  meId — свой аккаунт клиента (в ИП пишут несколько людей: «моё» — только своё). */
  thread?: number | null; orgId?: number | null; meId?: number | null
}>()
const emit = defineEmits<{ openOrder: [id: number]; read: []; sent: [] }>()
const MAX_PHOTOS = 6
const items = ref<ChatMessage[]>([])
const more = ref(false)
const loadingOld = ref(false)
const text = ref('')
const busy = ref(false)
const error = ref('')
const box = ref<HTMLElement | null>(null)
const input = ref<HTMLTextAreaElement | null>(null)
const quick = ref<InstanceType<typeof QuickReplies> | null>(null)
const pending = ref<Photo[]>([])
const uploading = ref(0)
const viewer = ref<string | null>(null)
const menuFor = ref<number | null>(null)
// К какому заказу отнести следующее сообщение: null — «без заказа»
const ctx = ref<number | null>(null)
const ctxTouched = ref(false)
const touch = () => matchMedia('(pointer: coarse)').matches

const base = () => (props.staff ? `/admin/chats/${props.customerId}` : '/me/chat')
const msgPath = () => (props.staff ? `${base()}/messages` : base())
const isOrg = computed(() => props.thread !== undefined && props.thread !== null)
const mine = (m: ChatMessage) => (props.staff ? m.author === 'staff'
  : m.author === 'customer' && (!isOrg.value || !m.customer_id || !props.meId || m.customer_id === props.meId))
const orderList = computed(() => (isOrg.value ? [] : props.orders ?? []))
const q = (extra: Record<string, number> = {}) => (isOrg.value ? { thread: props.thread ?? 0, ...extra } : extra)
const canSend = computed(() => !busy.value && !uploading.value && (!!text.value.trim() || pending.value.length > 0))
useDraft(() => msgPath() + (isOrg.value ? `#${props.thread}` : ''), text)
const sendKey = useSendKey(() => [text.value.trim(), pending.value.map((p) => p.url)])
const numberOf = (id: number | null | undefined) => orderList.value.find((o) => o.id === id)?.number

watch(() => [props.defaultOrder, props.focusOrder, props.customerId], () => {
  if (!ctxTouched.value) ctx.value = props.focusOrder ?? props.defaultOrder ?? null
}, { immediate: true })
watch(() => [props.customerId, props.thread], () => { ctxTouched.value = false; ctx.value = props.focusOrder ?? props.defaultOrder ?? null; items.value = []; more.value = false; load() })

// ---- лента: дни и «отрезки» одного заказа ----
const DAY = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long' })
const TIME = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' })
function dayLabel(iso: string) {
  const d = new Date(iso), now = new Date()
  const k = (x: Date) => x.toDateString()
  const y = new Date(now); y.setDate(now.getDate() - 1)
  if (k(d) === k(now)) return 'Сегодня'
  if (k(d) === k(y)) return 'Вчера'
  return DAY.format(d) + (d.getFullYear() !== now.getFullYear() ? ` ${d.getFullYear()}` : '')
}
const rows = computed(() => {
  const out: { m: ChatMessage; day?: string; tag?: boolean; tail: boolean }[] = []
  let prevDay = '', prevOrder: number | null | undefined = undefined
  items.value.forEach((m, i) => {
    const day = dayLabel(m.at)
    const newDay = day !== prevDay
    const o = m.author === 'system' ? prevOrder : (m.order_id ?? null)
    const cur = m.order_id ?? null
    const tag = m.author !== 'system' && (cur ? newDay || cur !== prevOrder : prevOrder != null)
    const next = items.value[i + 1]
    const tail = !next || next.author !== m.author || dayLabel(next.at) !== day || (next.order_id ?? null) !== (m.order_id ?? null)
    out.push({ m, day: newDay ? day : undefined, tag, tail: tail || m.author === 'system' })
    prevDay = day; prevOrder = o
  })
  return out
})
const dim = (m: ChatMessage) => props.focusOrder != null && m.author !== 'system' && m.order_id !== props.focusOrder

// ---- загрузка ----
const nearBottom = () => !box.value || box.value.scrollHeight - box.value.scrollTop - box.value.clientHeight < 120
const toBottom = async (smooth = false) => { await nextTick(); box.value?.scrollTo({ top: box.value.scrollHeight, behavior: smooth ? 'smooth' : 'auto' }) }
async function load() {
  if (props.staff && !props.customerId) return
  try {
    const r = await api<{ items: ChatMessage[]; more: boolean }>(msgPath(), { staff: props.staff, query: q() })
    const stick = nearBottom() || !items.value.length
    const prevLast = items.value[items.value.length - 1]?.id ?? 0
    const grew = r.items.length && r.items[r.items.length - 1]?.id !== items.value[items.value.length - 1]?.id
    // подгруженную раньше историю не теряем
    const oldest = r.items[0]?.id ?? Infinity
    items.value = [...items.value.filter((m) => m.id < oldest), ...r.items]
    if (!items.value.length || items.value[0].id >= oldest) more.value = r.more
    emit('read')
    if (grew && stick) await toBottom(!!items.value.length)
    else if (grew && prevLast) unseen.value += items.value.filter((m) => m.id > prevLast && m.author !== (props.staff ? 'staff' : 'customer')).length
  } catch (e) { error.value = (e as Error).message }
}
async function loadOlder() {
  if (!more.value || loadingOld.value || !items.value.length) return
  loadingOld.value = true
  const h = box.value?.scrollHeight ?? 0
  try {
    const r = await api<{ items: ChatMessage[]; more: boolean }>(msgPath(), { staff: props.staff, query: q({ before: items.value[0].id }) })
    items.value = [...r.items, ...items.value]; more.value = r.more
    await nextTick()
    if (box.value) box.value.scrollTop += box.value.scrollHeight - h
  } finally { loadingOld.value = false }
}
// Пока читаете историю, новые сообщения не дёргают ленту — внизу плашка «↓ N новых»
const unseen = ref(0)
const onScroll = () => {
  if (box.value && box.value.scrollTop < 80) loadOlder()
  if (unseen.value && nearBottom()) unseen.value = 0
}
const jumpDown = () => { unseen.value = 0; toBottom(true) }

async function send() {
  if (!canSend.value) return
  busy.value = true; error.value = ''
  try {
    const attachments = pending.value.map(({ url, thumb, w, h }) => ({ url, thumb, w, h }))
    const m = await api<ChatMessage>(msgPath(), { method: 'POST', staff: props.staff, idem: sendKey.get(),
      body: { text: text.value.trim(), attachments, order_id: isOrg.value ? (props.thread || null) : ctx.value, auto: false } })
    sendKey.done()
    items.value = [...items.value.filter((x) => x.id !== m.id), m]
    text.value = ''; pending.value = []
    grow(); await toBottom(true)
    emit('sent')
  } catch (e) { error.value = sendError(e) } finally { busy.value = false }
}
async function retag(m: ChatMessage, orderId: number | null) {
  menuFor.value = null
  try {
    const r = await api<ChatMessage>(`/admin/chats/messages/${m.id}`, { method: 'PATCH', staff: true, body: { order_id: orderId } })
    items.value = items.value.map((x) => (x.id === m.id ? r : x))
  } catch (e) { error.value = (e as Error).message }
}
async function pick(all: File[]) {
  const files = all.slice(0, MAX_PHOTOS - pending.value.length)
  for (const f of files) {
    if (f.size > 40 * 1024 * 1024) { error.value = 'Фото больше 40 МБ'; continue }
    uploading.value++
    try {
      const small = await shrinkImage(f)
      pending.value.push(await uploadWithRetry<Photo>(`${base()}/photos`, () => { const fd = new FormData(); fd.append('file', small); return fd }, props.staff))
    } catch (err) { error.value = (err as Error).message } finally { uploading.value-- }
  }
}
// Быстрый ответ: в пустое поле — целиком, иначе дописываем через пробел
function insert(t: string) {
  text.value = text.value.trim() ? `${text.value.trimEnd()} ${t}` : t
  nextTick(() => { grow(); input.value?.focus() })
}
// Клавиатура с подсказками (Android, iPhone) набирает слово «черновиком»: событие ввода приходит раньше, чем
// черновик перенёсся на новую строку, и поле вырастало только после пробела. Меряем после отрисовки и на
// каждое изменение черновика.
let growRaf = 0
function growSoon() { cancelAnimationFrame(growRaf); growRaf = requestAnimationFrame(() => { grow(); growRaf = requestAnimationFrame(grow) }) }
function grow() {
  const el = input.value
  if (!el) return
  // растёт с текстом; курсор всегда виден
  el.style.height = 'auto'
  // до ~5 строк, дальше — прокрутка внутри поля (на низком экране с клавиатурой — не больше трети видимой области)
  const max = Math.min(136, Math.max(64, Math.round((window.visualViewport?.height ?? innerHeight) * 0.33)))
  el.style.height = Math.min(el.scrollHeight + 2, max) + 'px'
  el.style.overflowY = el.scrollHeight + 2 > max ? 'auto' : 'hidden'
}
function choose(id: number | null) { ctx.value = id; ctxTouched.value = true; input.value?.focus() }

// новые сообщения — сразу (поток событий), плюс страховочный опрос
let lt: number | undefined
useLive(props.staff ? '/admin/events' : '/me/events', !!props.staff, (e) => {
  const { cid, org } = e as unknown as { cid?: number; org?: number }
  if (props.staff && cid && cid !== props.customerId && !(org && org === props.orgId)) return
  if (['message', 'read', 'items', 'reconnect'].includes(e.kind)) { clearTimeout(lt); lt = window.setTimeout(load, 250) }
})
let poll: number | undefined
onMounted(() => { load(); poll = window.setInterval(() => { if (!document.hidden) load() }, 30_000) })
onBeforeUnmount(() => clearInterval(poll))
const closeMenu = () => { menuFor.value = null }
onMounted(() => document.addEventListener('click', closeMenu))
onBeforeUnmount(() => document.removeEventListener('click', closeMenu))
defineExpose({ focus: () => input.value?.focus(), reload: load })
</script>

<template>
  <div class="flex h-full min-h-0 flex-col">
    <div ref="box" class="nice-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-4 sm:px-5" @scroll.passive="onScroll">
      <p v-if="loadingOld" class="pb-2 text-center text-xs muted">Загружаем историю…</p>
      <div v-if="!items.length" class="grid h-full place-items-center px-6 text-center">
        <div>
          <span class="mx-auto grid h-14 w-14 place-items-center rounded-full bg-wine-50 text-wine-600 dark:bg-night-line dark:text-wine-200"><Icon name="chat" :size="26" /></span>
          <p class="mt-3 font-semibold">{{ staff ? 'Переписки пока нет' : 'Напишите менеджеру' }}</p>
          <p class="mt-1 text-sm muted">{{ staff ? 'Напишите клиенту первым — сообщение придёт ему на сайт и в Telegram.' : 'Вопросы по заказам, наличию и ценам — ответ придёт сюда и в Telegram.' }}</p>
        </div>
      </div>
      <template v-for="r in rows" :key="r.m.id">
        <div v-if="r.day" class="sticky top-0 z-[1] my-3 flex justify-center first:mt-0">
          <span class="rounded-full bg-white/90 px-3 py-1 text-[11px] font-semibold text-ink-soft shadow-card backdrop-blur dark:bg-night-card/90 dark:text-wine-200/70">{{ r.day }}</span>
        </div>
        <p v-if="r.m.author === 'system'" class="mx-auto my-2 max-w-[90%] rounded-xl bg-wine-50/80 px-3 py-1.5 text-center text-xs muted dark:bg-night-line"
          :class="dim(r.m) ? 'opacity-50' : ''">
          <button v-if="r.m.order_id && r.m.order_number" type="button" class="font-semibold text-wine-700 hover:underline dark:text-wine-200" @click="emit('openOrder', r.m.order_id)">№{{ r.m.order_number }}</button>
          {{ r.m.text }} · {{ TIME.format(new Date(r.m.at)) }}
        </p>
        <template v-else>
          <div v-if="r.tag" class="mb-1 mt-3 flex" :class="mine(r.m) ? 'justify-end' : 'justify-start'">
            <button type="button" class="inline-flex h-6 items-center gap-1 rounded-full bg-wine-50 px-2.5 text-[11px] font-semibold text-wine-700 transition hover:bg-wine-100 dark:bg-night-line dark:text-wine-200"
              :class="dim(r.m) ? 'opacity-50' : ''" @click="r.m.order_id && emit('openOrder', r.m.order_id)">
              <template v-if="r.m.order_id"><Icon name="list" :size="12" />Заказ №{{ r.m.order_number }}</template>
              <template v-else><Icon name="chat" :size="12" />Общий вопрос</template>
            </button>
          </div>
          <div class="group flex items-end gap-1.5 transition-opacity" :class="[mine(r.m) ? 'flex-row-reverse' : '', r.tail ? 'mb-2' : 'mb-0.5', dim(r.m) ? 'opacity-50' : '']">
            <div class="relative max-w-[78%] rounded-2xl px-3.5 py-2 text-[15px] leading-snug sm:max-w-[70%]" @click.stop="staff && orderList.length && touch() && (menuFor = menuFor === r.m.id ? null : r.m.id)"
              :class="[mine(r.m) ? 'bg-wine-700 text-white' : 'bg-white shadow-card dark:bg-night-line dark:shadow-none',
                       r.tail ? (mine(r.m) ? 'rounded-br-md' : 'rounded-bl-md') : '',
                       r.m.kind === 'claim' ? 'ring-2 ring-amber-400' : '']">
              <p v-if="!mine(r.m) && r.m.author === 'staff'" class="text-[11px] font-semibold text-wine-600 dark:text-wine-300">{{ r.m.by || 'Менеджер' }}</p>
              <p v-else-if="!mine(r.m) && r.m.who" class="text-[11px] font-semibold text-wine-600 dark:text-wine-300">{{ r.m.who }}</p>
              <div v-if="r.m.attachments?.length" class="my-1 grid gap-1" :class="r.m.attachments.length > 1 ? 'grid-cols-2' : 'grid-cols-1'">
                <button v-for="a in r.m.attachments" :key="a.url" type="button" class="overflow-hidden rounded-xl" @click="viewer = a.url">
                  <img :src="a.thumb" alt="Фото" class="aspect-square w-full max-w-[240px] object-cover" loading="lazy" />
                </button>
              </div>
              <p v-if="r.m.text" class="whitespace-pre-line break-words [overflow-wrap:anywhere]">{{ r.m.text }}</p>
              <p class="mt-0.5 flex items-center justify-end gap-1 text-[10px] leading-none" :class="mine(r.m) ? 'text-white/70' : 'muted'">
                <span v-if="r.m.source === 'telegram'" title="Из Telegram">Telegram ·</span>{{ TIME.format(new Date(r.m.at)) }}
                <Icon v-if="mine(r.m)" name="check" :size="12" :class="r.m.read ? '' : 'opacity-60'" />
              </p>
            </div>
            <!-- Менеджер: отнести сообщение к другому заказу -->
            <div v-if="staff && orderList.length" class="relative shrink-0" @click.stop>
              <button type="button" class="grid h-7 w-7 place-items-center rounded-full muted transition hover:bg-wine-50 dark:hover:bg-night-line"
                :class="touch() ? 'invisible' : 'opacity-0 group-hover:opacity-100'" aria-label="К какому заказу" @click="menuFor = menuFor === r.m.id ? null : r.m.id">
                <Icon name="more" :size="16" />
              </button>
              <div v-if="menuFor === r.m.id" class="absolute bottom-8 z-10 w-56 rounded-2xl bg-white p-1.5 shadow-lift dark:bg-night-card dark:ring-1 dark:ring-night-line"
                :class="mine(r.m) ? 'right-0' : 'left-0'">
                <p class="px-2.5 pb-1 pt-1.5 text-[11px] font-semibold uppercase tracking-wide muted">Отнести к заказу</p>
                <button v-for="o in orderList" :key="o.id" type="button" class="flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-sm hover:bg-wine-50 dark:hover:bg-night-line" @click="retag(r.m, o.id)">
                  <span>№{{ o.number }} <span class="muted">· {{ ORDER_STATUS[o.status].label }}</span></span><Icon v-if="r.m.order_id === o.id" name="check" :size="14" />
                </button>
                <button type="button" class="flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-left text-sm hover:bg-wine-50 dark:hover:bg-night-line" @click="retag(r.m, null)">
                  Без заказа<Icon v-if="!r.m.order_id" name="check" :size="14" />
                </button>
              </div>
            </div>
          </div>
        </template>
      </template>
      <div v-if="unseen" class="pointer-events-none sticky bottom-1 z-[2] flex justify-center">
        <button type="button" class="pointer-events-auto inline-flex h-9 items-center gap-1.5 rounded-full bg-wine-700 px-4 text-sm font-semibold text-white shadow-lift" @click="jumpDown">
          <Icon name="chevron" :size="14" class="rotate-90" />{{ unseen }} {{ unseen === 1 ? 'новое' : unseen < 5 ? 'новых' : 'новых' }}</button>
      </div>
    </div>

    <form class="shrink-0 border-t border-wine-100 bg-white/70 px-3 pb-3 pt-2 backdrop-blur dark:border-night-line dark:bg-night-card/70 sm:px-4"
      :style="{ paddingBottom: 'max(var(--safe-bottom), 12px)' }" @submit.prevent="send">
      <!-- О чём сообщение: заказ или общий вопрос -->
      <div v-if="orderList.length" class="no-scrollbar -mx-1 mb-2 flex items-center gap-1.5 overflow-x-auto px-1">
        <span class="shrink-0 text-xs muted">Тема:</span>
        <button v-for="o in orderList" :key="o.id" type="button" class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-xs font-semibold transition"
          :class="ctx === o.id ? 'border-wine-700 bg-wine-700 text-white dark:border-wine-500 dark:bg-wine-600' : 'border-wine-100 bg-white text-ink dark:border-night-line dark:bg-night-card dark:text-wine-100'"
          @click="choose(o.id)">
          №{{ o.number }}<span class="font-normal opacity-75">{{ ORDER_STATUS[o.status].label }}</span>
        </button>
        <button type="button" class="inline-flex h-8 shrink-0 items-center rounded-full border px-3 text-xs font-semibold transition"
          :class="ctx === null ? 'border-wine-700 bg-wine-700 text-white dark:border-wine-500 dark:bg-wine-600' : 'border-wine-100 bg-white text-ink dark:border-night-line dark:bg-night-card dark:text-wine-100'"
          @click="choose(null)">Общий вопрос</button>
      </div>
      <div v-if="pending.length || uploading" class="no-scrollbar mb-2 flex gap-2 overflow-x-auto">
        <div v-for="(p, i) in pending" :key="p.url" class="relative shrink-0">
          <img :src="p.thumb" alt="" class="h-16 w-16 rounded-xl object-cover" />
          <button type="button" class="absolute -right-1.5 -top-1.5 grid h-6 w-6 place-items-center rounded-full bg-ink text-white" aria-label="Убрать фото" @click="pending.splice(i, 1)"><Icon name="x" :size="12" /></button>
        </div>
        <div v-for="n in uploading" :key="'u' + n" class="grid h-16 w-16 shrink-0 animate-pulse place-items-center rounded-xl bg-wine-50 text-wine-400 dark:bg-night-line"><Icon name="camera" :size="20" /></div>
      </div>
      <QuickReplies v-if="staff" ref="quick" bare inline :client-name="clientName" @pick="insert" />
      <div class="flex items-end gap-2">
        <AttachButton :disabled="pending.length + uploading >= MAX_PHOTOS" :quick="staff" @files="pick" @quick="quick?.show()" />
        <textarea ref="input" v-model="text" rows="1" maxlength="2000" enterkeyhint="send"
          class="input h-11 min-h-11 flex-1 resize-none overflow-hidden py-2.5 leading-snug" :placeholder="placeholder || (staff ? 'Сообщение клиенту' : 'Сообщение менеджеру')"
          @input="growSoon" @compositionupdate="growSoon" @compositionend="growSoon" @keyup="growSoon" @keydown.enter.exact="(e: KeyboardEvent) => { if (!touch()) { e.preventDefault(); send() } }" />
        <button class="btn-primary h-11 w-11 shrink-0 p-0" :disabled="!canSend" aria-label="Отправить" @mousedown.prevent><Icon name="send" :size="18" /></button>
      </div>
      <p v-if="error" class="mt-2 text-xs text-red-600">{{ error }}</p>
    </form>

    <Teleport to="body">
      <Transition name="fade">
        <div v-if="viewer" class="fixed inset-0 z-[80] grid place-items-center bg-black/90 p-3" role="dialog" aria-label="Фото" @click="viewer = null">
          <img :src="viewer" alt="Фото" class="max-h-full max-w-full rounded-xl object-contain" />
          <button type="button" class="absolute right-3 grid h-11 w-11 place-items-center rounded-full bg-white/15 text-white" :style="{ top: 'max(var(--safe-top), 12px)' }" aria-label="Закрыть"><Icon name="x" /></button>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>
