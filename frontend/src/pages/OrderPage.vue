<script setup lang="ts">
import { deliveryPlace } from '@/composables/delivery'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import { ITEM_STATUS, ORDER_STATUS, type Order, type OrderItem, type Quote } from '@/api/types'
import { dateTime, dayMonth, money, itemIcon, vocab } from '@/api/format'
import { useCart } from '@/stores/cart'
import { useAuth } from '@/stores/auth'
import Icon from '@/components/Icon.vue'
import OrderChat from '@/components/OrderChat.vue'
import BottomSheet from '@/components/BottomSheet.vue'
import type { Photo } from '@/api/types'
import { useLive } from '@/composables/live'

const props = defineProps<{ id: string }>()
const route = useRoute()
const router = useRouter()
const cart = useCart()
const order = ref<Order | null>(null)
const auth = useAuth()
// заказ ИП: «показывать переписку в общем чате» (владелец и «все адреса»)
async function toggleCommon(on: boolean) {
  if (!order.value) return
  try { await api(`/orders/${order.value.id}/chat`, { method: 'PATCH', body: { in_common: on } }); order.value.chat_in_common = on }
  catch (e) { note.value = (e as Error).message }
}
const error = ref('')
const busy = ref(false)
const note = ref('')
const created = computed(() => route.query.created === '1')

const STEPS = ['new', 'accepted', 'processing', 'assembled', 'done'] as const
const stepIndex = computed(() => {
  const s = order.value?.status
  if (!s || s === 'cancelled') return -1
  if (s === 'awaiting') return 2
  return STEPS.indexOf(s as (typeof STEPS)[number])
})

async function load() {
  try { order.value = await api<Order>(`/orders/${props.id}`) } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
// Статус, позиции и сообщения обновляются сами, без перезагрузки страницы
const chatTick = ref(0)
useLive('/me/events', false, (e) => {
  if (e.kind === 'reconnect') { load(); chatTick.value++; return }  // связь вернулась — события могли пропасть
  if (e.order_id !== Number(props.id)) return
  if (e.kind === 'message') chatTick.value++
  else if (e.kind !== 'read') { load(); chatTick.value++ }
})

const deciding = ref<number | null>(null)
async function decide(it: OrderItem, accept: boolean) {
  if (!accept && !confirm(`Отказаться от замены? Позиция «${it.title}» будет убрана из заказа.`)) return
  deciding.value = it.id; note.value = ''
  try { order.value = await api<Order>(`/orders/${props.id}/items/${it.id}/decision`, { method: 'POST', body: { accept } }) }
  catch (e) { note.value = (e as Error).message; await load() } finally { deciding.value = null }
}

// Оценка заказа (после завершения; изменить можно 7 дней)
const stars = ref(0)
const ratingText = ref('')
const rateBusy = ref(false)
const rateEdit = ref(false)
const RATE_HINT = ['', 'Очень плохо', 'Плохо', 'Нормально', 'Хорошо', 'Отлично']
async function rate() {
  if (!stars.value) return
  rateBusy.value = true; note.value = ''
  try {
    await api(`/orders/${props.id}/rating`, { method: 'POST', body: { rating: stars.value, comment: ratingText.value } })
    rateEdit.value = false
    await load(); chatTick.value++
  } catch (e) { note.value = (e as Error).message } finally { rateBusy.value = false }
}
function editRating() { stars.value = order.value?.rating ?? 0; ratingText.value = order.value?.rating_comment ?? ''; rateEdit.value = true }

// Претензия: причина, описание, фото
const claimOpen = ref(false)
const claim = ref({ reason: '', text: '' })
const claimPhotos = ref<Photo[]>([])
const claimUploading = ref(0)
const claimBusy = ref(false)
const claimError = ref('')
const claimFile = ref<HTMLInputElement | null>(null)
const claimCam = ref<HTMLInputElement | null>(null)
async function claimPick(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files ?? []).slice(0, 6 - claimPhotos.value.length)
  ;(e.target as HTMLInputElement).value = ''
  for (const f of files) {
    claimUploading.value++
    try {
      const fd = new FormData(); fd.append('file', f)
      claimPhotos.value.push(await api<Photo>(`/orders/${props.id}/photos`, { method: 'POST', body: fd }))
    } catch (err) { claimError.value = (err as Error).message } finally { claimUploading.value-- }
  }
}
async function sendClaim() {
  claimError.value = ''
  if (!claim.value.reason) { claimError.value = 'Выберите, что случилось'; return }
  if (!claim.value.text.trim() && !claimPhotos.value.length) { claimError.value = 'Опишите проблему или приложите фото'; return }
  claimBusy.value = true
  try {
    await api(`/orders/${props.id}/claim`, { method: 'POST', retry: true, body: { ...claim.value, attachments: claimPhotos.value } })
    claimOpen.value = false; claim.value = { reason: '', text: '' }; claimPhotos.value = []
    await load(); chatTick.value++
    note.value = 'Претензия отправлена менеджеру. Ответ придёт в чат заказа и в Telegram.'
  } catch (e) { claimError.value = (e as Error).message } finally { claimBusy.value = false }
}

async function repeat() {
  busy.value = true; note.value = ''
  try {
    const q = await api<Quote>(`/orders/${props.id}/repeat`, { method: 'POST' })
    cart.addLines(q.lines, q.version_id)
    const miss = q.missing_titles?.length ?? 0
    if (!q.lines.length) { note.value = 'Этих позиций сейчас нет в прайсе.'; return }
    if (miss) sessionStorage.setItem('repeat_note', `Не добавлено (нет в прайсе): ${q.missing_titles!.join(', ')}`)
    router.push('/cart')
  } catch (e) { note.value = (e as Error).message } finally { busy.value = false }
}

async function cancel() {
  if (!confirm('Отменить заказ?')) return
  busy.value = true
  try { order.value = await api<Order>(`/orders/${props.id}/cancel`, { method: 'POST' }); await load() } catch (e) { note.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-xl px-4">
    <header class="flex items-center gap-2 py-5">
      <RouterLink to="/profile" class="grid h-10 w-10 place-items-center rounded-full hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Назад"><Icon name="back" /></RouterLink>
      <h1 class="h-serif text-3xl">{{ order?.kind === 'preorder' ? 'Предзаказ' : 'Заказ' }}<template v-if="order"> №{{ order.number }}</template></h1>
    </header>

    <p v-if="error" class="card p-5 text-sm">{{ error }}</p>

    <template v-if="order">
      <section v-if="created" class="card mb-4 overflow-hidden">
        <div class="bg-gradient-to-br from-wine-700 to-wine-900 p-6 text-white">
          <div class="grid h-12 w-12 place-items-center rounded-full bg-white/15"><Icon name="check" :size="26" /></div>
          <p class="mt-4 font-serif text-2xl font-bold">Заказ отправлен</p>
          <p class="mt-1 text-sm text-white/80">
            Менеджер получил заявку №{{ order.number }}, проверит наличие и свяжется с вами
            <template v-if="order.contact.phone">по номеру {{ order.contact.phone }}</template>.
          </p>
        </div>
      </section>

      <section class="card p-5">
        <div class="flex items-center justify-between gap-3">
          <span class="rounded-full px-3 py-1 text-xs font-semibold" :class="ORDER_STATUS[order.status].cls">{{ ORDER_STATUS[order.status].label }}</span>
          <span class="text-xs muted">{{ dateTime(order.created_at) }}</span>
        </div>
        <ol v-if="stepIndex >= 0" class="mt-5 flex items-center gap-1.5" aria-label="Ход заказа">
          <li v-for="(s, i) in STEPS" :key="s" class="h-1.5 flex-1 rounded-full" :class="i <= stepIndex ? 'bg-wine-600' : 'bg-wine-100 dark:bg-night-line'" :title="ORDER_STATUS[s].label" />
        </ol>
        <p v-if="order.status === 'awaiting'" class="mt-3 text-sm">Менеджер ждёт вашего подтверждения — он свяжется с вами.</p>
        <dl class="mt-4 grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 text-sm">
          <dt class="muted">Контакт</dt><dd>{{ order.contact.name }}, {{ order.contact.phone }}</dd>
          <template v-if="order.contact.company"><dt class="muted">Компания</dt><dd>{{ order.contact.company }}</dd></template>
          <template v-if="order.delivery"><dt class="muted">{{ order.delivery.type === 'pickup' ? 'Получение' : 'Доставка' }}</dt>
            <dd><span class="font-medium">{{ order.delivery.type_label }}</span><template v-if="deliveryPlace(order.delivery)"><br />{{ deliveryPlace(order.delivery) }}</template>
              <span v-if="order.delivery.contact_name || order.delivery.contact_phone" class="block text-xs muted">Принимает: {{ [order.delivery.contact_name, order.delivery.contact_phone].filter(Boolean).join(' · ') }}</span></dd></template>
          <template v-if="order.desired_date"><dt class="muted">Дата</dt><dd>{{ dayMonth(order.desired_date) }}</dd></template>
          <template v-if="order.comment"><dt class="muted">Комментарий</dt><dd class="whitespace-pre-line">{{ order.comment }}</dd></template>
        </dl>
      </section>

      <section v-if="order.decisions" class="card mt-4 border border-violet-200 bg-violet-50/70 p-4 text-sm dark:border-violet-900/50 dark:bg-violet-900/20">
        <p class="font-semibold text-violet-900 dark:text-violet-100">Нужно ваше решение</p>
        <p class="mt-0.5 text-violet-900/80 dark:text-violet-100/80">Часть позиций не приехала — менеджер предлагает замену. Подтвердите или откажитесь ниже.</p>
      </section>

      <section class="card mt-4 p-4">
        <ul class="divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="it in order.items" :key="it.id" class="py-2.5">
            <div class="flex items-center gap-3" :class="it.status === 'removed' ? 'opacity-50' : ''">
              <img v-if="it.image" :src="it.image" alt="" class="h-14 w-11 shrink-0 rounded-xl object-cover" loading="lazy" />
              <div v-else class="grid h-14 w-11 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="18" /></div>
              <div class="min-w-0 flex-1">
                <p class="text-sm font-medium leading-snug" :class="it.status === 'removed' ? 'line-through' : ''">{{ it.title }}</p>
                <p class="text-xs tabular-nums muted">{{ it.qty }} × {{ money(it.unit_price) }}<template v-if="it.pack_qty && it.pack_qty > 1"> · по {{ it.pack_qty }} шт.</template></p>
                <p v-if="it.status && it.status !== 'ok'" class="mt-1 inline-block rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="ITEM_STATUS[it.status].cls">
                  {{ ITEM_STATUS[it.status].label }}<template v-if="it.status === 'replaced' && it.replacement?.original_title"> · было «{{ it.replacement.original_title }}»</template><template v-if="it.status_note && it.status !== 'replaced'"> · {{ it.status_note }}</template>
                </p>
              </div>
              <p class="text-sm font-semibold tabular-nums" :class="it.status === 'removed' ? 'line-through' : ''">{{ money(it.line_total) }}</p>
            </div>
            <!-- Предложение замены: клиент решает сам -->
            <div v-if="it.status === 'replace' && it.replacement?.state === 'proposed'" class="mt-2 rounded-2xl border border-violet-200 p-3 dark:border-violet-900/50">
              <p class="text-xs font-semibold text-violet-800 dark:text-violet-200">Вместо этой позиции предлагаем</p>
              <div class="mt-2 flex items-center gap-3">
                <img v-if="it.replacement.image" :src="it.replacement.image" alt="" class="h-14 w-11 shrink-0 rounded-xl object-cover" loading="lazy" />
                <div class="min-w-0 flex-1">
                  <p class="text-sm font-medium leading-snug">{{ it.replacement.title }}</p>
                  <p class="text-xs tabular-nums muted">{{ it.replacement.qty }} × {{ money(it.replacement.unit_price) }}</p>
                </div>
                <p class="text-sm font-semibold tabular-nums">{{ money(it.replacement.line_total) }}</p>
              </div>
              <p v-if="it.replacement.note" class="mt-2 text-xs muted">{{ it.replacement.note }}</p>
              <div class="mt-3 grid grid-cols-2 gap-2">
                <button class="btn-primary h-10 text-sm" :disabled="deciding === it.id" @click="decide(it, true)">Согласен</button>
                <button class="btn-ghost h-10 text-sm" :disabled="deciding === it.id" @click="decide(it, false)">Не нужно</button>
              </div>
            </div>
          </li>
        </ul>
        <div class="mt-2 space-y-1 border-t border-wine-100 pt-3 dark:border-night-line">
          <template v-if="order.discount_pct">
            <p class="flex justify-between text-sm"><span class="muted">Сумма</span><span class="tabular-nums">{{ money(order.subtotal ?? order.total) }}</span></p>
            <p class="flex justify-between text-sm text-emerald-700 dark:text-emerald-400"><span>Ваша скидка {{ order.discount_pct }}%</span>
              <span class="tabular-nums">−{{ money((order.subtotal ?? order.total) - order.total) }}</span></p>
          </template>
          <p class="flex items-baseline justify-between"><span class="text-sm muted">Итого</span>
            <span class="text-2xl font-bold tabular-nums text-wine-800 dark:text-wine-50">{{ money(order.total) }}</span></p>
        </div>
        <p class="mt-2 text-xs muted">Цены на момент оформления. Итоговую сумму подтверждает менеджер.</p>
      </section>

      <!-- Претензия: статус -->
      <section v-if="order.claim_status" class="card mt-4 flex items-start gap-3 p-4 text-sm"
        :class="order.claim_status === 'open' ? 'border border-amber-300 bg-amber-50/80 dark:border-amber-800/60 dark:bg-amber-900/20' : ''">
        <span class="grid h-9 w-9 shrink-0 place-items-center rounded-full" :class="order.claim_status === 'open' ? 'bg-amber-200/70 text-amber-900 dark:bg-amber-800/50 dark:text-amber-100' : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200'">
          <Icon :name="order.claim_status === 'open' ? 'alert' : 'check'" :size="18" />
        </span>
        <div>
          <p class="font-semibold">{{ order.claim_status === 'open' ? 'Претензия на рассмотрении' : 'Претензия решена' }}</p>
          <p class="muted">{{ order.claim_status === 'open' ? 'Менеджер разберётся и ответит в чате ниже.' : 'Если остались вопросы — напишите в чат.' }}</p>
        </div>
      </section>

      <!-- Оценка -->
      <section v-if="order.status === 'done' && (order.can_rate || order.rating)" class="card mt-4 p-5">
        <template v-if="order.rating && !rateEdit">
          <div class="flex items-center justify-between gap-3">
            <div>
              <p class="text-sm font-semibold">Ваша оценка</p>
              <p class="mt-1 flex gap-0.5 text-amber-500"><Icon v-for="n in 5" :key="n" name="star" :size="20" :class="n <= order.rating ? 'fill-current' : 'opacity-30'" /></p>
            </div>
            <button v-if="order.can_rate" class="text-sm font-semibold text-wine-700 dark:text-wine-300" @click="editRating">Изменить</button>
          </div>
          <p v-if="order.rating_comment" class="mt-2 text-sm muted">«{{ order.rating_comment }}»</p>
        </template>
        <template v-else>
          <p class="text-sm font-semibold">Как вам заказ?</p>
          <p class="text-xs muted">Оценка видна только нам — она помогает работать лучше</p>
          <div class="mt-3 flex items-center gap-1" role="radiogroup" aria-label="Оценка">
            <button v-for="n in 5" :key="n" type="button" role="radio" :aria-checked="stars === n" :aria-label="`${n} из 5`"
              class="grid h-11 w-11 place-items-center rounded-xl text-amber-500 transition active:scale-90" @click="stars = n">
              <Icon name="star" :size="30" :class="n <= stars ? 'fill-current' : 'opacity-35'" />
            </button>
            <span class="ml-2 text-sm muted">{{ RATE_HINT[stars] }}</span>
          </div>
          <template v-if="stars">
            <textarea v-model="ratingText" rows="2" maxlength="1000" class="input mt-3 h-auto resize-none py-2.5"
              :placeholder="stars <= 3 ? 'Что было не так? Мы разберёмся' : 'Комментарий (необязательно)'" />
            <div class="mt-3 flex gap-2">
              <button class="btn-primary h-11 flex-1 text-sm" :disabled="rateBusy" @click="rate">Отправить оценку</button>
              <button v-if="rateEdit" class="btn-ghost h-11 text-sm" @click="rateEdit = false">Отмена</button>
            </div>
          </template>
        </template>
      </section>

      <button v-if="order.can_claim && order.claim_status !== 'open'" class="card mt-4 flex w-full items-center gap-3 p-4 text-left transition active:scale-[.99]" @click="claimOpen = true">
        <span class="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200"><Icon name="alert" :size="20" /></span>
        <span class="min-w-0 flex-1">
          <span class="block text-sm font-semibold">Проблема с заказом?</span>
          <span class="block text-xs muted">{{ vocab.claim_hint }}</span>
        </span>
        <Icon name="chevron" :size="18" class="muted" />
      </button>

      <div v-if="order.org_id" class="card mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 p-3 text-sm">
        <span class="min-w-0 flex-1"><span class="font-semibold">Заказ ИП</span><span class="muted"> · {{ order.mine ? 'ваш' : `оформил(а) ${order.contact?.name || 'сотрудник'}` }}</span></span>
        <label v-if="order.can_toggle_chat" class="inline-flex cursor-pointer items-center gap-1.5 text-xs">
          <input type="checkbox" :checked="order.chat_in_common" class="h-4 w-4 accent-wine-700" @change="toggleCommon(($event.target as HTMLInputElement).checked)" />
          Переписка видна в общем чате ИП
        </label>
        <span v-else class="text-xs muted">{{ order.chat_in_common ? 'Переписка видна в общем чате ИП' : 'У заказа своя ветка чата' }}</span>
      </div>
      <OrderChat class="mt-4" :order-id="order.id" :tick="chatTick" :unread="order.unread" :title="`Чат по заказу №${order.number}`" :me-id="auth.customer?.id" />
      <RouterLink :to="order.org_id ? '/chat' : `/chat?order=${order.id}`" class="mt-2 flex items-center justify-center gap-1 py-1 text-sm font-medium text-wine-700 hover:underline dark:text-wine-200">{{ order.org_id ? 'Общий чат ИП' : 'Вся переписка с менеджером' }}<Icon name="chevron" :size="14" /></RouterLink>

      <BottomSheet :open="claimOpen" title="Проблема с заказом" @close="claimOpen = false">
        <p class="text-sm muted">Что случилось?</p>
        <div class="mt-2 flex flex-wrap gap-2">
          <button v-for="(label, key) in order.claim_reasons" :key="key" type="button" class="chip" :class="{ 'chip-active': claim.reason === key }" @click="claim.reason = String(key)">{{ label }}</button>
        </div>
        <textarea v-model="claim.text" rows="3" maxlength="2000" class="input mt-4 h-auto resize-none py-3" placeholder="Опишите: какие позиции, сколько штук, что не так" />
        <p class="mt-4 text-sm muted">Фото (до 6) — так менеджер решит быстрее</p>
        <div class="mt-2 flex flex-wrap gap-2">
          <div v-for="(p, i) in claimPhotos" :key="p.url" class="relative">
            <img :src="p.thumb" alt="" class="h-20 w-20 rounded-2xl object-cover" />
            <button type="button" class="absolute -right-1.5 -top-1.5 grid h-6 w-6 place-items-center rounded-full bg-ink text-white" aria-label="Убрать фото" @click="claimPhotos.splice(i, 1)"><Icon name="x" :size="12" /></button>
          </div>
          <div v-for="n in claimUploading" :key="'u' + n" class="grid h-20 w-20 animate-pulse place-items-center rounded-2xl bg-wine-50 text-wine-400 dark:bg-night-line"><Icon name="camera" /></div>
          <template v-if="claimPhotos.length + claimUploading < 6">
            <button type="button" class="flex h-20 w-20 flex-col items-center justify-center gap-1 rounded-2xl border-2 border-dashed border-wine-200 text-wine-600 dark:border-night-line dark:text-wine-200" @click="claimCam?.click()">
              <Icon name="camera" :size="22" /><span class="text-[11px] font-semibold">Камера</span>
            </button>
            <button type="button" class="flex h-20 w-20 flex-col items-center justify-center gap-1 rounded-2xl border-2 border-dashed border-wine-200 text-wine-600 dark:border-night-line dark:text-wine-200" @click="claimFile?.click()">
              <Icon name="image" :size="22" /><span class="text-[11px] font-semibold">Галерея</span>
            </button>
          </template>
          <!-- Камера и галерея — разные поля: на Android 14+ поле без capture открывает только галерею -->
          <input ref="claimCam" type="file" accept="image/*" capture="environment" class="hidden" @change="claimPick" />
          <input ref="claimFile" type="file" accept="image/*" multiple class="hidden" @change="claimPick" />
        </div>
        <p v-if="claimError" class="mt-3 text-sm text-red-600">{{ claimError }}</p>
        <button class="btn-primary mt-5 w-full" :disabled="claimBusy || claimUploading > 0" @click="sendClaim">Отправить менеджеру</button>
      </BottomSheet>

      <p v-if="note" class="mt-4 rounded-2xl bg-wine-50 p-3 text-sm dark:bg-night-line">{{ note }}</p>
      <div class="mt-4 grid gap-2">
        <button class="btn-primary" :disabled="busy" @click="repeat"><Icon name="refresh" :size="18" />Повторить заказ</button>
        <button v-if="order.status === 'new' && order.can_act !== false" class="btn-ghost" :disabled="busy" @click="cancel">Отменить заказ</button>
        <RouterLink v-if="created" to="/catalog" class="btn-ghost">Вернуться в каталог</RouterLink>
      </div>
    </template>
  </main>
</template>
