<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '@/stores/auth'
import { useCart, usePreCart } from '@/stores/cart'
import { closesText, usePreorder } from '@/composables/preorder'
import { discountOf } from '@/composables/discount'
import { useInfo } from '@/stores/info'
import { api, ApiError, isOffline, newKey } from '@/api/client'
import type { CustomerPoint, DeliveryInput, Order, Quote } from '@/api/types'
import DeliveryPicker from '@/components/DeliveryPicker.vue'
import { deliveryBody, deliveryValid, useDeliveryOptions } from '@/composables/delivery'
import DatePick from '@/components/DatePick.vue'
import { money, plural } from '@/api/format'
import { haptic } from '@/composables/telegram'
import Icon from '@/components/Icon.vue'
import OrderingClosed from '@/components/OrderingClosed.vue'
import { useOrdering } from '@/composables/ordering'
import { useAccess } from '@/composables/access'
import AccessBanner from '@/components/AccessBanner.vue'

const auth = useAuth()
const route = useRoute()
// ?pre=1 — оформление предзаказа: своя корзина, без желаемой даты, расписание приёма заказов не действует
const pre = route.query.pre === '1'
const cart = pre ? usePreCart() : useCart()
const { preorder, reload: reloadPreorder } = usePreorder()
const disc = computed(() => discountOf(auth.customer?.discount_pct, cart.total))
const back = pre ? '/cart?pre=1' : '/cart'
const info = useInfo()
const router = useRouter()
const access = useAccess()

const form = reactive({ name: '', phone: '', company: '', comment: '', desired_date: '' })
const busy = ref(false)
const error = ref('')
const changes = ref<string[]>([])
const editContacts = ref(false)

// Доставка: способ обязателен; последний выбор запоминаем — обычно клиент возит в одну и ту же точку
const LAST = 'delivery-last'
const points = ref<CustomerPoint[]>([])
const last = (() => { try { return JSON.parse(localStorage.getItem(LAST) || 'null') } catch { return null } })()
const delivery = ref<DeliveryInput>({ type: last?.type, point_id: last?.point_id ?? null, address: '', title: '', contact_name: '', contact_phone: '', save: true })
const deliveryEl = ref<HTMLElement | null>(null)
// ИП: заказ оформляется для адреса организации, доступного этому человеку
const org = computed(() => auth.customer?.org ?? null)
async function loadPoints() {
  if (!auth.isAuthed) return
  try {
    points.value = (await api<{ items: CustomerPoint[] }>('/me/points')).items
    const d = delivery.value
    if (d.point_id && !points.value.some((p) => p.id === d.point_id)) d.point_id = null
    if (d.type && (org.value || d.type !== 'pickup') && !d.point_id && points.value.length) d.point_id = points.value[0].id
  } catch { /* выберет адрес вручную */ }
}
watch(() => auth.isAuthed, (v) => { if (v) loadPoints() })

// Ключ повтора заказа: при обрыве связи заказ мог уже сохраниться — повторная отправка с тем же ключом
// вернёт тот же заказ, а не создаст второй. Хранится на устройстве (мини-приложение могут закрыть и открыть),
// но только для той же корзины и не дольше часа — новая корзина получает новый ключ.
const KEY = pre ? 'checkout_key_pre' : 'checkout_key'
const cartSig = () => JSON.stringify([auth.customer?.id, cart.catalogLines.map((l) => [l.id, l.qty]), cart.customLines.map((l) => [l.title, l.qty])])
function idemKey() {
  const sig = cartSig()
  try {
    const s = JSON.parse(localStorage.getItem(KEY) || 'null')
    if (s && s.sig === sig && Date.now() - s.t < 3600_000) return s.k as string
  } catch { /* испорчен — новый */ }
  const k = newKey()
  try { localStorage.setItem(KEY, JSON.stringify({ k, sig, t: Date.now() })) } catch { /* без хранилища — ключ на эту попытку */ }
  return k
}

// Комментарий и дата переживают перезагрузку (обновление приложения, обрыв)
const DRAFT = pre ? 'checkout_draft_pre' : 'checkout_draft'
try { Object.assign(form, JSON.parse(sessionStorage.getItem(DRAFT) || '{}')) } catch { /* нет черновика */ }
watch(() => [form.comment, form.desired_date], ([comment, desired_date]) => {
  try { sessionStorage.setItem(DRAFT, JSON.stringify({ comment, desired_date })) } catch { /* не страшно */ }
})

const today = new Date()
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const minDate = iso(today)
const maxDate = iso(new Date(today.getTime() + 90 * 864e5))
void minDate; void maxDate
const dopts = useDeliveryOptions()
const allowedDays = computed(() => (delivery.value.type && dopts.value?.days?.[delivery.value.type]) || [0, 1, 2, 3, 4, 5, 6])
const dateRequired = computed(() => allowedDays.value.length < 7)

watch(() => auth.customer, (c) => {
  if (!c) return
  form.name ||= c.name || ''
  form.phone ||= c.phone || ''
  form.company ||= c.company || ''
  // Контакты уже есть в профиле — показываем их свёрнуто, без повторного ввода
  editContacts.value = !(c.name && c.phone)
}, { immediate: true })

const contactsOk = computed(() => form.name.trim().length > 0 && form.phone.replace(/\D/g, '').length >= 10)

const { state: ordering, load: loadOrdering } = useOrdering()
onMounted(async () => {
  loadPoints()
  if (!pre) loadOrdering()
  else reloadPreorder()
  if (!cart.catalogLines.length) return
  try {
    const q = await api<Quote>('/cart/quote', { method: 'POST', retry: true, body: { items: cart.catalogLines.map((l) => ({ product_id: l.id, qty: l.qty })), preorder: pre } })
    changes.value = cart.applyQuote(q)
  } catch { /* проверим при отправке */ }
})

// Дописать в открытый заказ: тот же вид, дата и адрес, заказ ещё «Новый» и менеджер разрешил — по умолчанию дописываем
interface MergeCandidate { id: number; number: number; total: number; positions: number; delivery: string }
const candidates = ref<MergeCandidate[]>([])
const mergeTo = ref<number | null>(null)  // null — оформить отдельным заказом
const mergeNote = ref('')
const sepChosen = ref(false)  // клиент сам выбрал «отдельным заказом» — не переключаем обратно
let candSeq = 0
let candTimer: ReturnType<typeof setTimeout> | undefined
async function loadCandidates() {
  const seq = ++candSeq
  const d = delivery.value
  if (!auth.isAuthed || !cart.positions || !deliveryValid(d, !!org.value)) { candidates.value = []; mergeTo.value = null; return }
  const b = deliveryBody(d, !!org.value)
  const query: Record<string, string | number> = { kind: pre ? 'preorder' : 'order', type: b.type }
  if (!pre && form.desired_date) query.desired_date = form.desired_date
  if (b.point_id) query.point_id = b.point_id
  else if (b.address) query.address = b.address
  try {
    const r = await api<{ items: MergeCandidate[] }>('/cart/merge', { query })
    if (seq !== candSeq) return
    candidates.value = r.items
    if (!r.items.some((c) => c.id === mergeTo.value)) mergeTo.value = sepChosen.value || mergeNote.value ? null : r.items[0]?.id ?? null
  } catch { if (seq === candSeq) { candidates.value = []; mergeTo.value = null } }
}
watch(() => [auth.isAuthed, form.desired_date, delivery.value.type, delivery.value.point_id, delivery.value.address, cart.positions], () => {
  clearTimeout(candTimer)
  candTimer = setTimeout(loadCandidates, 400)
}, { immediate: true })
const mergeOrder = computed(() => candidates.value.find((c) => c.id === mergeTo.value) ?? null)

function done(order: Order, created: boolean) {
  localStorage.setItem(LAST, JSON.stringify({ type: order.delivery?.type ?? delivery.value.type, point_id: order.delivery?.point_id ?? null }))
  // Корзина очищается только после того, как сервер сохранил заказ
  localStorage.removeItem(KEY)
  sessionStorage.removeItem(DRAFT)
  cart.clear()
  haptic('success')
  auth.init().catch(() => {})
  router.replace(created ? { path: `/orders/${order.id}`, query: { created: '1' } } : { path: `/orders/${order.id}` })
}

async function submit() {
  error.value = ''
  if (!contactsOk.value) { editContacts.value = true; error.value = 'Укажите имя и телефон'; return }
  if (!deliveryValid(delivery.value, !!org.value) || (org.value && !delivery.value.point_id && !org.value.owner)) {
    error.value = !delivery.value.type ? 'Выберите способ получения' : org.value ? 'Выберите адрес организации' : 'Укажите адрес доставки'
    deliveryEl.value?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    return
  }
  if (!pre && dateRequired.value && !form.desired_date) {
    error.value = 'Выберите дату получения'
    return
  }
  busy.value = true
  try {
    if (mergeOrder.value) {
      const order = await api<Order & { merged: boolean }>('/cart/merge', {
        method: 'POST',
        body: {
          order_id: mergeOrder.value.id, kind: pre ? 'preorder' : 'order', desired_date: pre ? null : form.desired_date || null,
          delivery: deliveryBody(delivery.value, !!org.value),
          items: cart.catalogLines.map((l) => ({ product_id: l.id, qty: l.qty })),
          custom: pre ? cart.customLines.map((l) => ({ title: l.title, qty: l.qty, unit: l.price_unit === 'piece' ? 'piece' : 'pack' })) : [],
          comment: form.comment.trim() || null, expected_total: cart.total, idempotency_key: idemKey(),
        },
        retry: true,  // ключ повтора в теле: повтор не допишет второй раз
      })
      done(order, !order.merged)
      return
    }
    const order = await api<Order>('/orders', {
      method: 'POST',
      body: {
        items: cart.catalogLines.map((l) => ({ product_id: l.id, qty: l.qty })),
        custom: pre ? cart.customLines.map((l) => ({ title: l.title, qty: l.qty, unit: l.price_unit === 'piece' ? 'piece' : 'pack' })) : [],
        name: form.name.trim(), phone: form.phone.trim(), company: form.company.trim() || null,
        comment: form.comment.trim() || null, desired_date: pre ? null : form.desired_date || null,
        expected_total: cart.total, idempotency_key: idemKey(), kind: pre ? 'preorder' : 'order',
        delivery: deliveryBody(delivery.value, !!org.value),
      },
      retry: true,  // повтор безопасен: ключ повтора в теле, сервер вернёт уже созданный заказ
    })
    done(order, true)
  } catch (e) {
    haptic('error')
    if (e instanceof ApiError && e.status === 409 && e.data?.code === 'merge_unavailable') {
      // менеджер успел принять заказ (или он больше не подходит) — предлагаем оформить отдельно
      mergeNote.value = String(e.data.message || 'В этот заказ уже нельзя дописать — оформите отдельным заказом.')
      candidates.value = candidates.value.filter((c) => c.id !== mergeTo.value)
      mergeTo.value = null
      loadCandidates()
    } else if (e instanceof ApiError && e.status === 409 && e.data?.code === 'cart_changed') {
      changes.value = cart.applyQuote(e.data.quote as Quote)
      error.value = cart.positions ? 'Цены или наличие изменились. Проверьте заказ и отправьте ещё раз.' : `Позиций из заказа больше нет в ${pre ? 'каталоге' : 'прайсе'}.`
    } else if (e instanceof ApiError && e.status === 409 && e.data?.code === 'preorder_closed') {
      reloadPreorder()
      error.value = 'Предзаказ закрылся. Позиции сохранены — оформите, когда он снова откроется.'
    } else if (e instanceof ApiError && e.status === 409 && e.data?.code === 'ordering_closed') {
      ordering.value = e.data.ordering as typeof ordering.value
      error.value = ''
    } else if (e instanceof ApiError && e.status === 401) {
      router.push({ path: '/login', query: { next: route.fullPath } })
    } else if (isOffline(e)) {
      error.value = `Нет связи — ${pre ? 'предзаказ' : 'заказ'} мог не дойти. Нажмите «Отправить» ещё раз: дубля не будет, корзина сохранена.`
    } else {
      error.value = (e as Error).message || 'Не удалось отправить заказ. Проверьте соединение и попробуйте ещё раз.'
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-xl px-4">
    <header class="flex items-center gap-2 py-5">
      <RouterLink :to="back" class="grid h-10 w-10 place-items-center rounded-full hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Назад"><Icon name="back" /></RouterLink>
      <h1 class="h-serif text-3xl">{{ pre ? 'Предзаказ' : 'Оформление' }}</h1>
    </header>

    <div v-if="!cart.positions" class="card px-6 py-14 text-center">
      <Icon name="bag" :size="40" class="mx-auto text-wine-300" />
      <p class="mt-3 font-semibold">В заказе пока пусто</p>
      <RouterLink to="/catalog" class="btn-primary mx-auto mt-6 w-fit">Перейти в каталог</RouterLink>
    </div>

    <div v-else-if="auth.ready && !auth.isAuthed" class="card p-5 text-center">
      <Icon name="user" :size="40" class="mx-auto text-wine-300" />
      <p class="mt-3 font-semibold">Войдите, чтобы отправить заказ</p>
      <p class="mt-1 text-sm muted">Так менеджер сможет связаться с вами, а заказы сохранятся в профиле. Корзина никуда не денется.</p>
      <RouterLink :to="{ path: '/login', query: { next: route.fullPath } }" class="btn-primary mt-5 w-full">Войти</RouterLink>
    </div>

    <!-- Включено одобрение регистраций, а аккаунт ещё не одобрен — заказ недоступен -->
    <AccessBanner v-else-if="!access.open.value" />

    <form v-else class="space-y-4" @submit.prevent="submit">
      <OrderingClosed v-if="!pre && ordering && !ordering.open" :state="ordering" />
      <p v-if="pre && preorder.open && preorder.closes_at" class="flex items-center gap-2 px-1 text-sm muted">
        <Icon name="calendar" :size="16" />Предзаказ принимаем {{ closesText(preorder.closes_at) }}
      </p>
      <div v-if="pre && !preorder.open" class="card border-l-4 border-amber-400 p-4 text-sm">
        <p class="font-semibold">Предзаказ сейчас закрыт</p>
        <p class="mt-0.5 muted">Позиции сохранены — оформить можно, когда он снова откроется.</p>
      </div>
      <div v-if="changes.length" class="card border-l-4 border-amber-400 p-4 text-sm">
        <p class="flex items-center gap-2 font-semibold"><Icon name="alert" :size="18" class="text-amber-500" />{{ pre ? 'Каталог обновился' : 'Прайс обновился' }}</p>
        <ul class="mt-1.5 space-y-0.5 muted"><li v-for="c in changes" :key="c">{{ c }}</li></ul>
      </div>

      <!-- Состав -->
      <section class="card p-5">
        <div class="mb-2 flex items-center justify-between">
          <p class="text-sm font-semibold">{{ cart.positions }} {{ plural(cart.positions, 'позиция', 'позиции', 'позиций') }}</p>
          <RouterLink :to="back" class="text-sm font-semibold text-wine-700 dark:text-wine-300">Изменить</RouterLink>
        </div>
        <ul class="divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="l in cart.lines" :key="l.id" class="flex items-center gap-3 py-2">
            <img v-if="l.image" :src="l.image" alt="" class="h-12 w-10 shrink-0 rounded-xl object-cover" loading="lazy" />
            <div class="min-w-0 flex-1">
              <p class="truncate text-sm font-medium">{{ l.title }}</p>
              <p class="text-xs tabular-nums muted">{{ l.qty }} {{ l.custom && l.price_unit === 'piece' ? 'шт.' : 'упак.' }}<template v-if="l.custom"> · своя позиция</template><template v-if="l.unit_price"> × {{ money(l.unit_price) }}</template><template v-else> · цену назовёт менеджер</template></p>
            </div>
            <p v-if="l.unit_price" class="text-sm font-semibold tabular-nums">{{ money(l.unit_price * l.qty) }}</p>
          </li>
        </ul>
        <div v-if="cart.total > 0" class="mt-2 space-y-1 border-t border-wine-100 pt-3 dark:border-night-line">
          <template v-if="disc.pct">
            <p class="flex justify-between text-sm"><span class="muted">Сумма</span><span class="tabular-nums">{{ money(cart.total) }}</span></p>
            <p class="flex justify-between text-sm text-emerald-700 dark:text-emerald-400"><span>Ваша скидка {{ disc.pct }}%</span><span class="tabular-nums">−{{ money(disc.amount) }}</span></p>
          </template>
          <p class="flex items-baseline justify-between"><span class="text-sm muted">Итого</span>
            <span class="text-2xl font-bold tabular-nums text-wine-800 dark:text-wine-50">{{ money(disc.total) }}</span></p>
          <p v-if="cart.customLines.length" class="text-right text-xs muted">без своих позиций — их цену назовёт менеджер</p>
        </div>
      </section>

      <!-- Получение -->
      <section ref="deliveryEl" class="card p-5">
        <p class="mb-3 text-sm font-semibold">Получение *</p>
        <DeliveryPicker v-model="delivery" :points="points" :org="!!org" :new-address="!!org?.owner" :can-save="!org" />
      </section>

      <!-- Контакты -->
      <section class="card p-5">
        <div class="flex items-center justify-between">
          <p class="text-sm font-semibold">Контакты</p>
          <button v-if="!editContacts" type="button" class="text-sm font-semibold text-wine-700 dark:text-wine-300" @click="editContacts = true">Изменить</button>
        </div>
        <div v-if="!editContacts" class="mt-2 text-sm">
          <p class="font-medium">{{ form.name }}<span v-if="form.company" class="muted"> · {{ form.company }}</span></p>
          <p class="tabular-nums muted">{{ form.phone }}</p>
        </div>
        <div v-else class="mt-3 space-y-3">
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Имя *</span>
            <input v-model="form.name" class="input" autocomplete="name" required maxlength="200" /></label>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Телефон *</span>
            <input v-model="form.phone" class="input" type="tel" inputmode="tel" placeholder="+7 900 000-00-00" autocomplete="tel" required maxlength="32" /></label>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Компания</span>
            <input v-model="form.company" class="input" autocomplete="organization" placeholder="Необязательно" maxlength="200" /></label>
        </div>
      </section>

      <section class="card space-y-3 p-4">
        <div v-if="!pre"><span class="mb-1.5 block text-xs font-medium muted">{{ dateRequired ? 'Дата получения *' : 'Желаемая дата получения' }}</span>
          <DatePick v-model="form.desired_date" :days="allowedDays" :required="dateRequired" /></div>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Комментарий к заказу</span>
          <textarea v-model="form.comment" class="input h-24 resize-none py-3" maxlength="2000" placeholder="Например: удобное время звонка, пожелания по сборке" /></label>
      </section>

      <!-- Открытый заказ на ту же дату и адрес: дописать в него или оформить отдельно -->
      <section v-if="candidates.length || mergeNote" class="card p-4" aria-labelledby="merge-h">
        <p id="merge-h" class="px-1 text-sm font-semibold">У вас уже есть {{ pre ? 'предзаказ' : 'заказ' }} на эту дату и адрес</p>
        <p v-if="mergeNote" class="mt-2 rounded-2xl bg-amber-50 p-3 text-sm dark:bg-night-line">{{ mergeNote }}</p>
        <div class="mt-2 space-y-2" role="radiogroup">
          <label v-for="c in candidates" :key="c.id"
            class="flex min-h-[52px] cursor-pointer items-center gap-3 rounded-2xl border px-3 py-2.5"
            :class="mergeTo === c.id ? 'border-wine-600 bg-wine-50 dark:bg-night-line' : 'border-wine-100 dark:border-night-line'">
            <input v-model="mergeTo" type="radio" name="merge" :value="c.id" @change="sepChosen = false" class="h-5 w-5 shrink-0 accent-wine-700" />
            <span class="min-w-0 flex-1">
              <span class="block text-sm font-medium">Добавить в {{ pre ? 'предзаказ' : 'заказ' }} №{{ c.number }}</span>
              <span class="block truncate text-xs tabular-nums muted">{{ money(c.total) }} · {{ c.positions }} {{ plural(c.positions, 'позиция', 'позиции', 'позиций') }}<template v-if="c.delivery"> · {{ c.delivery }}</template></span>
            </span>
          </label>
          <label class="flex min-h-[52px] cursor-pointer items-center gap-3 rounded-2xl border px-3 py-2.5"
            :class="mergeTo === null ? 'border-wine-600 bg-wine-50 dark:bg-night-line' : 'border-wine-100 dark:border-night-line'">
            <input v-model="mergeTo" type="radio" name="merge" :value="null" @change="sepChosen = true" class="h-5 w-5 shrink-0 accent-wine-700" />
            <span class="text-sm font-medium">Оформить отдельным {{ pre ? 'предзаказом' : 'заказом' }}</span>
          </label>
        </div>
      </section>

      <p class="px-1 text-xs leading-relaxed muted">
        {{ pre ? 'Предзаказ' : 'Заказ' }} — это заявка менеджеру. Наличие и условия менеджер подтвердит после оформления. Оплата на сайте не требуется.
      </p>
      <p v-if="error" class="rounded-2xl bg-wine-50 p-3 text-sm font-medium text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>
      <button class="btn-primary h-14 w-full text-base" :disabled="busy || !cart.positions || (pre ? !preorder.open : !!ordering && !ordering.open)">
        <Icon v-if="!busy" name="send" :size="20" />{{ busy ? 'Отправляем…' : mergeOrder ? `Добавить в №${mergeOrder.number}` + (disc.total > 0 ? ` · +${money(disc.total)}` : '') : (pre ? 'Отправить предзаказ' : 'Отправить заказ') + (disc.total > 0 ? ` · ${money(disc.total)}` : '') }}
      </button>
    </form>
  </main>
</template>
