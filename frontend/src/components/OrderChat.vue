<script setup lang="ts">
import { shrinkImage, uploadWithRetry } from '@/composables/image'
import { lockScroll } from '@/composables/keyboard'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'
import { sendError, useDraft, useSendKey } from '@/composables/draft'
import type { ChatMessage, Photo } from '@/api/types'
import { dateTime } from '@/api/format'
import Icon from '@/components/Icon.vue'
import AttachButton from '@/components/AttachButton.vue'

// Чат клиента и менеджера по заказу. staff — открыт из админки (свои сообщения справа у менеджера).
// На телефоне при вводе чат разворачивается на весь экран, а поле ввода стоит прямо над клавиатурой
// (высота — по видимой области, --vvh). Можно прикладывать фото (претензии по качеству и т. п.).
const props = defineProps<{ orderId: number | string; staff?: boolean; tick?: number; disabled?: boolean; title?: string; unread?: number
  /** ИП: в ветке пишут несколько людей — «моё» только своё */
  meId?: number | null }>()
const emit = defineEmits<{ read: [] }>()
const MAX_PHOTOS = 6
const items = ref<ChatMessage[]>([])
const text = ref('')
const busy = ref(false)
const error = ref('')
const box = ref<HTMLElement | null>(null)
const input = ref<HTMLTextAreaElement | null>(null)
const pending = ref<(Photo & { local?: string })[]>([])
const uploading = ref(0)
const viewer = ref<string | null>(null)
const full = ref(false)
const mobile = () => matchMedia('(pointer: coarse) and (max-width: 1023px)').matches
const base = () => (props.staff ? '/admin' : '') + `/orders/${props.orderId}`
const mine = (m: ChatMessage) => (props.staff ? m.author === 'staff'
  : m.author === 'customer' && (!m.customer_id || !props.meId || m.customer_id === props.meId))
// Телефон: в карточке только превью последнего сообщения — сам чат открывается на весь экран
const seen = ref(false)
const last = computed(() => [...items.value].reverse().find((m) => m.author !== 'system') ?? items.value[items.value.length - 1])
const lastWho = (m: ChatMessage) => m.author === 'system' ? '' : mine(m) ? 'Вы: ' : m.author === 'staff' ? `${m.by || 'Менеджер'}: ` : `${m.who || 'Клиент'}: `
const canSend = computed(() => !busy.value && !uploading.value && (!!text.value.trim() || pending.value.length > 0))
useDraft(() => base(), text)
const sendKey = useSendKey(() => [text.value.trim(), pending.value.map((p) => p.url)])

const toBottom = async () => { await nextTick(); box.value?.scrollTo({ top: box.value.scrollHeight }) }
async function load() {
  try {
    const r = await api<{ items: ChatMessage[] }>(base() + '/messages', { staff: props.staff })
    const grew = r.items.length !== items.value.length
    items.value = r.items
    emit('read')
    if (grew) await toBottom()
  } catch (e) { error.value = (e as Error).message }
}
async function send() {
  if (!canSend.value) return
  busy.value = true; error.value = ''
  try {
    const attachments = pending.value.map(({ url, thumb, w, h }) => ({ url, thumb, w, h }))
    await api(base() + '/messages', { method: 'POST', body: { text: text.value.trim(), attachments }, staff: props.staff, idem: sendKey.get() })
    sendKey.done()
    text.value = ''; pending.value = []
    grow()
    await load()
  } catch (e) { error.value = sendError(e) } finally { busy.value = false }
}

async function pick(all: File[]) {
  const files = all.slice(0, MAX_PHOTOS - pending.value.length)
  error.value = ''
  for (const f of files) {
    if (f.size > 40 * 1024 * 1024) { error.value = 'Фото больше 40 МБ'; continue }
    uploading.value++
    try {
      const small = await shrinkImage(f)
      const p = await uploadWithRetry<Photo>(base() + '/photos', () => { const fd = new FormData(); fd.append('file', small); return fd }, props.staff)
      pending.value.push(p)
    } catch (err) { error.value = (err as Error).message } finally { uploading.value-- }
  }
}

// Клавиатура с подсказками (Android, iPhone) набирает слово «черновиком»: событие ввода приходит раньше, чем
// черновик перенёсся на новую строку, и поле вырастало только после пробела. Меряем после отрисовки и на
// каждое изменение черновика.
let growRaf = 0
function growSoon() { cancelAnimationFrame(growRaf); growRaf = requestAnimationFrame(() => { grow(); growRaf = requestAnimationFrame(grow) }) }
function grow() {
  const el = input.value
  if (!el) return
  el.style.height = 'auto'
  const max = Math.min(136, Math.max(64, Math.round((window.visualViewport?.height ?? innerHeight) * 0.33)))
  el.style.height = Math.min(el.scrollHeight + 2, max) + 'px'
  el.style.overflowY = el.scrollHeight + 2 > max ? 'auto' : 'hidden'
}

// Полноэкранный режим на телефоне
function open(e?: FocusEvent | Event) {
  // из фокуса поля — только на телефоне; по кнопке «Чат» — всегда
  if (full.value || (e && !mobile())) return
  full.value = true; seen.value = true
  document.documentElement.classList.add('chat-full')
  lockScroll(true)
  toBottom()
}
function close() {
  if (full.value) lockScroll(false)
  full.value = false
  document.documentElement.classList.remove('chat-full')
  input.value?.blur()
}
watch(() => props.tick, load)
onMounted(load)
onBeforeUnmount(() => { if (full.value) lockScroll(false); document.documentElement.classList.remove('chat-full') })
// Клавиатура меняет высоту видимой области — держим последние сообщения на виду
const keep = () => { if (full.value) toBottom() }
onMounted(() => window.visualViewport?.addEventListener('resize', keep))
onBeforeUnmount(() => window.visualViewport?.removeEventListener('resize', keep))
defineExpose({ open })
</script>

<template>
  <section :class="full ? 'fixed inset-x-0 z-[60] !m-0 flex flex-col bg-cream dark:bg-night' : 'card p-4'"
    :style="full ? { top: 'var(--vvt, 0px)', height: 'var(--vvh, 100dvh)' } : undefined">
    <header v-if="full" class="flex shrink-0 items-center gap-2 border-b border-wine-100 px-2 py-2 dark:border-night-line" :style="{ paddingTop: 'max(var(--safe-top), 8px)' }">
      <button type="button" class="grid h-10 w-10 place-items-center rounded-full" aria-label="Свернуть чат" @click="close"><Icon name="back" /></button>
      <p class="min-w-0 flex-1 truncate font-semibold">{{ title || (staff ? 'Чат с клиентом' : 'Чат с менеджером') }}</p>
    </header>
    <p v-else class="hidden items-center gap-2 text-sm font-semibold lg:flex"><Icon name="chat" :size="16" />{{ title || (staff ? 'Чат с клиентом' : 'Чат с менеджером') }}</p>

    <!-- Телефон: компактный блок-кнопка вместо встроенного чата -->
    <button v-if="!full" type="button" class="flex w-full items-center gap-3 text-left lg:hidden" @click="open()">
      <span class="relative grid h-11 w-11 shrink-0 place-items-center rounded-full bg-wine-700 text-white dark:bg-wine-600">
        <Icon name="chat" :size="20" />
        <span v-if="unread && !seen" class="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-amber-500 px-1 text-[10px] font-bold">{{ unread }}</span>
      </span>
      <span class="min-w-0 flex-1">
        <span class="block text-sm font-semibold">{{ staff ? 'Чат с клиентом' : 'Чат с менеджером' }}<span v-if="items.length" class="font-normal muted"> · {{ items.length }}</span></span>
        <span class="block truncate text-xs muted">
          <template v-if="last"><template v-if="last.attachments?.length && !last.text">📷 Фото</template><template v-else>{{ lastWho(last) }}{{ last.text }}</template></template>
          <template v-else>{{ staff ? 'Сообщений пока нет — напишите клиенту' : 'Есть вопрос по заказу? Напишите менеджеру' }}</template>
        </span>
      </span>
      <Icon name="chevron" :size="18" class="shrink-0 muted" />
    </button>

    <div ref="box" class="nice-scroll space-y-2 overflow-y-auto overscroll-contain" :class="full ? 'min-h-0 flex-1 px-3 py-3' : 'mt-3 hidden max-h-80 pr-1 lg:block'">
      <p v-if="!items.length" class="py-4 text-center text-sm muted">{{ staff ? 'Сообщений пока нет' : 'Есть вопрос по заказу? Напишите — менеджер ответит здесь и в Telegram.' }}</p>
      <template v-for="m in items" :key="m.id">
        <p v-if="m.author === 'system'" class="mx-auto max-w-[90%] rounded-xl bg-wine-50/70 px-3 py-1.5 text-center text-xs muted dark:bg-night-line">
          {{ m.text }} <span class="whitespace-nowrap opacity-70">· {{ dateTime(m.at) }}</span>
        </p>
        <div v-else class="flex" :class="mine(m) ? 'justify-end' : 'justify-start'">
          <div class="max-w-[78%] rounded-2xl px-3.5 py-2 text-sm"
            :class="[mine(m) ? 'rounded-br-md bg-wine-700 text-white' : 'rounded-bl-md bg-wine-50 dark:bg-night-line',
                     m.kind === 'claim' ? 'ring-2 ring-amber-400' : '']">
            <p v-if="!mine(m)" class="text-[11px] font-semibold opacity-70">{{ m.author === 'staff' ? (m.by || 'Менеджер') : (m.who || 'Клиент') }}</p>
            <div v-if="m.attachments?.length" class="my-1 grid gap-1" :class="m.attachments.length > 1 ? 'grid-cols-2' : 'grid-cols-1'">
              <button v-for="a in m.attachments" :key="a.url" type="button" class="overflow-hidden rounded-xl" @click="viewer = a.url">
                <img :src="a.thumb" alt="Фото" class="aspect-square w-full max-w-[220px] object-cover" loading="lazy" />
              </button>
            </div>
            <p v-if="m.text" class="whitespace-pre-line break-words [overflow-wrap:anywhere]">{{ m.text }}</p>
            <p class="mt-0.5 text-right text-[10px] opacity-60">{{ dateTime(m.at) }}<template v-if="mine(m)"> · {{ m.read ? 'прочитано' : 'отправлено' }}</template></p>
          </div>
        </div>
      </template>
    </div>

    <form v-if="!disabled" :class="full ? 'shrink-0 border-t border-wine-100 bg-cream px-2 pt-2 dark:border-night-line dark:bg-night' : 'mt-3 hidden lg:block'"
      :style="full ? { paddingBottom: 'max(var(--safe-bottom), 8px)' } : undefined" @submit.prevent="send">
      <div v-if="pending.length || uploading" class="mb-2 flex gap-2 overflow-x-auto no-scrollbar">
        <div v-for="(p, i) in pending" :key="p.url" class="relative shrink-0">
          <img :src="p.thumb" alt="" class="h-16 w-16 rounded-xl object-cover" />
          <button type="button" class="absolute -right-1.5 -top-1.5 grid h-6 w-6 place-items-center rounded-full bg-ink text-white" aria-label="Убрать фото" @click="pending.splice(i, 1)"><Icon name="x" :size="12" /></button>
        </div>
        <div v-for="n in uploading" :key="'u' + n" class="grid h-16 w-16 shrink-0 animate-pulse place-items-center rounded-xl bg-wine-50 text-wine-400 dark:bg-night-line"><Icon name="camera" :size="20" /></div>
      </div>
      <div class="flex items-end gap-2">
        <AttachButton :disabled="pending.length + uploading >= MAX_PHOTOS" @files="pick" />
        <textarea ref="input" v-model="text" rows="1" maxlength="2000" enterkeyhint="send"
          class="input h-11 min-h-11 flex-1 resize-none overflow-hidden py-2.5 leading-snug" :placeholder="staff ? 'Ответ клиенту' : 'Сообщение менеджеру'"
          @focus="open" @input="growSoon" @compositionupdate="growSoon" @compositionend="growSoon" @keyup="growSoon" @keydown.enter.exact="(e) => { if (!mobile()) { e.preventDefault(); send() } }" />
        <button class="btn-primary h-11 w-11 shrink-0 p-0" :disabled="!canSend" aria-label="Отправить" @mousedown.prevent><Icon name="send" :size="18" /></button>
      </div>
    </form>
    <p v-if="error" class="mt-2 px-2 text-xs text-red-600">{{ error }}</p>

    <Teleport to="body">
      <Transition name="fade">
        <div v-if="viewer" class="fixed inset-0 z-[70] grid place-items-center bg-black/90 p-3" role="dialog" aria-label="Фото" @click="viewer = null">
          <img :src="viewer" alt="Фото" class="max-h-full max-w-full rounded-xl object-contain" />
          <button type="button" class="absolute right-3 grid h-11 w-11 place-items-center rounded-full bg-white/15 text-white" :style="{ top: 'max(var(--safe-top), 12px)' }" aria-label="Закрыть"><Icon name="x" /></button>
        </div>
      </Transition>
    </Teleport>
  </section>
</template>
