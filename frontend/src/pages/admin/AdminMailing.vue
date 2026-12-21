<script setup lang="ts">
// Рассылка прайса: у каждого менеджера свой список адресов. Вставил почты — появились карточки;
// «Отправить» — каждому личное письмо со ссылкой, по которой клиент сразу попадает в свой аккаунт.
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { adminApi, salesStaff, team as loadTeam, type Team } from '@/api/admin'
import { dateTime, dayMonth, plural } from '@/api/format'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'

interface Contact {
  id: number; email: string; name: string; status: 'active' | 'paused' | 'unsubscribed' | 'bounced'; status_label: string
  error: string | null; sent_count: number; last_sent_at: string | null; last_visit_at: string | null; created_at: string
  manager_id: number | null; manager: string | null; customer: { id: number; name: string; orders: number } | null
}
interface MailingRow { id: number; subject: string; status: 'sending' | 'done' | 'stopped'; total: number; sent: number; failed: number; created_at: string; by: string | null }
interface Compose { price: { date_text: string; items: number; new_count: number } | null; subject: string; text: string; recipients: number; mail_ready: boolean; test_to: string; sending: boolean; style?: 'personal' | 'designed' }
interface ImportResult { added: number; already: number; taken: { email: string; manager: string }[]; invalid: string[]; invalid_count: number }

const contacts = ref<Contact[]>([])
const seeAll = ref(false)
const comp = ref<Compose | null>(null)
const history = ref<MailingRow[]>([])
const error = ref('')
const flash = ref('')
const busy = ref(false)
const form = reactive({ subject: '', text: '', style: 'personal' as 'personal' | 'designed' })
const tm = ref<Team | null>(null)
loadTeam().then((x) => (tm.value = x)).catch(() => {})

// ---- Загрузка
const q = ref('')
const manager = ref<string>('') // старшему: чей список смотреть
const filter = ref<'all' | Contact['status']>('all')
async function loadContacts() {
  const r = await adminApi<{ items: Contact[]; see_all: boolean }>('/admin/mailing/contacts', { query: { manager_id: manager.value || undefined } })
  contacts.value = r.items; seeAll.value = r.see_all
}
async function loadCompose(first = false) {
  comp.value = await adminApi<Compose>('/admin/mailing/compose')
  if (first) Object.assign(form, { subject: comp.value.subject, text: comp.value.text, style: comp.value.style ?? 'personal' })
}
async function loadHistory() { history.value = (await adminApi<{ items: MailingRow[] }>('/admin/mailing/history')).items }
onMounted(async () => {
  try { await Promise.all([loadContacts(), loadCompose(true), loadHistory()]) } catch (e) { error.value = (e as Error).message }
})
watch(manager, () => loadContacts().catch(() => {}))
// Пока идёт отправка — обновляем прогресс
const sendingNow = computed(() => history.value.find((m) => m.status === 'sending') ?? null)
let poll: number | undefined
watch(sendingNow, (s) => {
  clearInterval(poll)
  if (s) poll = window.setInterval(async () => { await loadHistory(); if (!sendingNow.value) { loadContacts(); loadCompose() } }, 3000)
}, { immediate: true })
onUnmounted(() => clearInterval(poll))

// ---- Список
const COUNTS = computed(() => {
  const c: Record<string, number> = { all: contacts.value.length, active: 0, paused: 0, unsubscribed: 0, bounced: 0 }
  for (const x of contacts.value) c[x.status]++
  return c
})
const FILTERS = [
  { k: 'all', l: 'Все' }, { k: 'active', l: 'Получают' }, { k: 'paused', l: 'Выключены' },
  { k: 'unsubscribed', l: 'Отписались' }, { k: 'bounced', l: 'Ошибка адреса' },
] as const
const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return contacts.value.filter((c) => (filter.value === 'all' || c.status === filter.value) &&
    (!t || c.email.includes(t) || c.name.toLowerCase().includes(t)))
})
const STATUS_CLS: Record<Contact['status'], string> = {
  active: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200',
  paused: 'bg-stone-200 text-stone-700 dark:bg-stone-800 dark:text-stone-300',
  unsubscribed: 'bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-100',
  bounced: 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-200',
}
const initial = (c: Contact) => (c.name || c.email).trim()[0]?.toUpperCase() ?? '@'

async function toggle(c: Contact) {
  try {
    const r = await adminApi<Contact>(`/admin/mailing/contacts/${c.id}`, { method: 'PATCH', body: { status: c.status === 'active' ? 'paused' : 'active' } })
    Object.assign(c, r); loadCompose()
  } catch (e) { error.value = (e as Error).message }
}
async function remove(c: Contact) {
  if (!confirm(`Удалить ${c.email} из списка?`)) return
  try { await adminApi(`/admin/mailing/contacts/${c.id}`, { method: 'DELETE' }); contacts.value = contacts.value.filter((x) => x.id !== c.id); loadCompose() }
  catch (e) { error.value = (e as Error).message }
}
// Имя редактируется прямо в карточке
const editing = ref<number | null>(null)
const editName = ref('')
function startEdit(c: Contact) { editing.value = c.id; editName.value = c.name }
async function saveName(c: Contact) {
  if (editing.value !== c.id) return
  editing.value = null
  if (editName.value.trim() === c.name) return
  try { Object.assign(c, await adminApi<Contact>(`/admin/mailing/contacts/${c.id}`, { method: 'PATCH', body: { name: editName.value } })) }
  catch (e) { error.value = (e as Error).message }
}

// ---- Добавление
const adding = ref(false)
const pasted = ref('')
const addFor = ref('')
const result = ref<ImportResult | null>(null)
const found = computed(() => new Set((pasted.value.match(/[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}/g) ?? []).map((x) => x.toLowerCase())).size)
function openAdd() { pasted.value = ''; result.value = null; addFor.value = ''; adding.value = true }
async function doImport() {
  busy.value = true; error.value = ''
  try {
    result.value = await adminApi<ImportResult>('/admin/mailing/contacts/import', { method: 'POST', body: { text: pasted.value, manager_id: addFor.value ? Number(addFor.value) : null } })
    pasted.value = ''
    await Promise.all([loadContacts(), loadCompose()])
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}

// ---- Отправка
const testTo = ref('')
const testOpen = ref(false)
watch(comp, (c) => { if (c && !testTo.value) testTo.value = c.test_to })
async function sendTest() {
  busy.value = true; error.value = ''; flash.value = ''
  try {
    await adminApi('/admin/mailing/send', { method: 'POST', body: { subject: form.subject, text: form.text, style: form.style, test_to: testTo.value } })
    flash.value = `Тестовое письмо отправлено на ${testTo.value}. Проверьте, не попало ли оно в спам.`
    testOpen.value = false
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function sendAll() {
  const n = comp.value?.recipients ?? 0
  if (!confirm(`Отправить прайс ${n} ${plural(n, 'клиенту', 'клиентам', 'клиентам')}?`)) return
  busy.value = true; error.value = ''; flash.value = ''
  try {
    await adminApi('/admin/mailing/send', { method: 'POST', body: { subject: form.subject, text: form.text, style: form.style } })
    await loadHistory()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function stop(m: MailingRow) {
  if (!confirm('Остановить рассылку? Тем, кому уже отправлено, письма останутся.')) return
  await adminApi(`/admin/mailing/history/${m.id}/stop`, { method: 'POST' }); await loadHistory()
}

async function removeMailing(m: MailingRow) {
  if (!confirm(`Удалить «${m.subject}» из истории?`)) return
  await adminApi(`/admin/mailing/history/${m.id}`, { method: 'DELETE' }); detail.value = null; await loadHistory()
}
async function clearHistory() {
  if (!confirm('Очистить историю прошлых рассылок? Список адресов останется.')) return
  await adminApi('/admin/mailing/history', { method: 'DELETE' }); await loadHistory()
}

// ---- Предпросмотр
const previewHtml = ref('')
const previewOpen = ref(false)
async function preview() {
  previewHtml.value = (await adminApi<{ html: string }>('/admin/mailing/preview', { method: 'POST', body: { text: form.text, style: form.style } })).html
  previewOpen.value = true
}

// ---- История: кому дошло
interface Rcpt { email: string; name: string; status: 'queued' | 'sent' | 'failed' | 'skipped'; error: string | null; sent_at: string | null; visited: boolean }
const detail = ref<(MailingRow & { recipients: Rcpt[] }) | null>(null)
async function openDetail(m: MailingRow) { detail.value = await adminApi(`/admin/mailing/history/${m.id}`) }
const RCPT: Record<Rcpt['status'], { l: string; cls: string }> = {
  queued: { l: 'В очереди', cls: 'muted' }, sent: { l: 'Отправлено', cls: 'text-emerald-700 dark:text-emerald-300' },
  failed: { l: 'Ошибка', cls: 'text-red-700 dark:text-red-300' }, skipped: { l: 'Пропущен', cls: 'muted' },
}
const pct = (m: MailingRow) => Math.round(((m.sent + m.failed) / Math.max(1, m.total)) * 100)
const editMail = ref(false)
</script>

<template>
  <div class="flex items-end justify-between gap-3">
    <div>
      <h1 class="h-serif text-3xl">Рассылка</h1>
      <p class="mt-1 text-sm muted">{{ COUNTS.all }} {{ plural(COUNTS.all, 'адрес', 'адреса', 'адресов') }} · получают {{ COUNTS.active }}</p>
    </div>
    <select v-if="seeAll && tm" v-model="manager" class="input h-10 w-auto text-sm" aria-label="Чей список">
      <option value="">Все менеджеры</option>
      <option v-for="m in salesStaff(tm)" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
    </select>
  </div>
  <p v-if="error" class="mt-3 rounded-2xl bg-red-50 p-3 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{{ error }}</p>
  <p v-if="flash" class="mt-3 rounded-2xl bg-emerald-50 p-3 text-sm text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">{{ flash }}</p>

  <div class="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_420px]">
    <!-- Клиенты -->
    <section class="order-2 xl:order-1">
      <div class="flex gap-2">
        <label class="relative min-w-0 flex-1">
          <Icon name="search" :size="18" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 muted" />
          <input v-model="q" type="search" class="input h-11 pl-10" placeholder="Почта или имя" />
        </label>
        <button class="btn-primary h-11 shrink-0 px-4 text-sm" @click="openAdd"><Icon name="plus" :size="18" />Добавить</button>
      </div>
      <div class="no-scrollbar -mx-4 mt-3 flex gap-2 overflow-x-auto px-4 sm:mx-0 sm:flex-wrap sm:px-0">
        <template v-for="f in FILTERS" :key="f.k">
          <button v-if="f.k === 'all' || COUNTS[f.k]" class="chip h-9 whitespace-nowrap" :class="{ 'chip-active': filter === f.k }" @click="filter = f.k">
            {{ f.l }} <span class="tabular-nums opacity-60">{{ COUNTS[f.k] }}</span>
          </button>
        </template>
      </div>

      <div v-if="!contacts.length" class="card mt-3 px-6 py-12 text-center">
        <Icon name="mail" :size="36" class="mx-auto text-wine-300" />
        <p class="mt-3 font-semibold">Список пока пуст</p>
        <p class="mt-1 text-sm muted">Скопируйте почты клиентов из таблицы или переписки и вставьте их</p>
        <button class="btn-primary mx-auto mt-4" @click="openAdd"><Icon name="plus" :size="18" />Добавить адреса</button>
      </div>

      <ul class="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
        <li v-for="c in shown" :key="c.id" class="card flex items-start gap-3 p-3" :class="c.status !== 'active' ? 'opacity-80' : ''">
          <span class="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-wine-50 font-semibold text-wine-700 dark:bg-night-line dark:text-wine-200">{{ initial(c) }}</span>
          <div class="min-w-0 flex-1">
            <input v-if="editing === c.id" v-model="editName" class="input h-8 px-2 text-sm" maxlength="200" placeholder="Имя или магазин" autofocus
              @keydown.enter="saveName(c)" @blur="saveName(c)" />
            <template v-else-if="c.name">
              <button class="block max-w-full truncate text-left text-sm font-semibold" title="Изменить имя" @click="startEdit(c)">
                {{ c.name }}<Icon name="edit" :size="12" class="ml-1 inline opacity-40" />
              </button>
              <p class="truncate text-xs muted">{{ c.email }}</p>
            </template>
            <template v-else>
              <p class="truncate text-sm font-semibold">{{ c.email }}</p>
              <button class="text-xs font-medium text-wine-600 dark:text-wine-300" @click="startEdit(c)">+ имя или магазин</button>
            </template>
            <div class="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
              <span class="rounded-full px-2 py-0.5 font-semibold" :class="STATUS_CLS[c.status]">{{ c.status_label }}</span>
              <RouterLink v-if="c.customer" :to="`/admin/customers/${c.customer.id}`" class="rounded-full bg-sky-100 px-2 py-0.5 font-semibold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">
                Клиент<template v-if="c.customer.orders"> · {{ c.customer.orders }} {{ plural(c.customer.orders, 'заказ', 'заказа', 'заказов') }}</template>
              </RouterLink>
              <span v-if="c.last_visit_at" class="muted">открыл прайс {{ dayMonth(c.last_visit_at) }}</span>
              <span v-else-if="c.last_sent_at" class="muted">отправлено {{ dayMonth(c.last_sent_at) }}</span>
              <span v-if="seeAll && c.manager" class="muted">· {{ c.manager }}</span>
            </div>
            <p v-if="c.error" class="mt-1 line-clamp-2 text-[11px] text-red-600 dark:text-red-300">{{ c.error }}</p>
          </div>
          <div class="flex shrink-0 items-center gap-1">
            <button v-if="c.status !== 'unsubscribed'" role="switch" :aria-checked="c.status === 'active'"
              :aria-label="c.status === 'active' ? 'Выключить рассылку' : 'Включить рассылку'"
              class="relative h-6 w-10 rounded-full transition" :class="c.status === 'active' ? 'bg-emerald-500' : 'bg-stone-300 dark:bg-stone-700'" @click="toggle(c)">
              <span class="absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all" :class="c.status === 'active' ? 'left-[18px]' : 'left-0.5'" />
            </button>
            <button class="grid h-9 w-9 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Удалить" @click="remove(c)"><Icon name="trash" :size="16" /></button>
          </div>
        </li>
      </ul>
      <p v-if="contacts.length && !shown.length" class="card mt-3 p-6 text-center text-sm muted">Ничего не нашлось</p>
    </section>

    <!-- Отправка и история -->
    <aside class="order-1 space-y-4 xl:order-2">
      <section class="card p-5">
        <div class="flex items-center gap-3">
          <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-wine-700 text-white"><Icon name="send" :size="20" /></span>
          <div class="min-w-0">
            <p class="font-semibold">Отправить прайс</p>
            <p v-if="comp?.price" class="text-xs muted">Прайс от {{ comp.price.date_text }} · {{ comp.price.items }} поз.<template v-if="comp.price.new_count"> · {{ comp.price.new_count }} новых</template></p>
            <p v-else-if="comp" class="text-xs text-amber-700 dark:text-amber-300">Прайс ещё не опубликован</p>
          </div>
        </div>

        <!-- Идёт отправка -->
        <div v-if="sendingNow" class="mt-4 rounded-2xl bg-wine-50/70 p-4 dark:bg-night-line">
          <div class="flex items-center justify-between text-sm">
            <span class="font-semibold">Отправляется…</span><span class="tabular-nums">{{ sendingNow.sent + sendingNow.failed }} из {{ sendingNow.total }}</span>
          </div>
          <div class="mt-2 h-2 overflow-hidden rounded-full bg-white dark:bg-night-card"><div class="h-full rounded-full bg-wine-600 transition-all" :style="{ width: pct(sendingNow) + '%' }" /></div>
          <p class="mt-2 text-xs muted">Письма уходят по одному, чтобы не попасть в спам. Страницу можно закрыть.</p>
          <button class="mt-2 text-xs font-semibold text-wine-700 underline dark:text-wine-300" @click="stop(sendingNow)">Остановить</button>
        </div>

        <template v-else>
          <p v-if="comp && !comp.mail_ready" class="mt-4 rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">Почта не подключена — обратитесь к разработчику</p>
          <!-- Телефон: письмо уже готово по шаблону — показываем тему и кнопку, поля открываются по «Изменить» -->
          <button v-if="!editMail" type="button" class="mt-3 flex w-full items-center gap-2 rounded-2xl bg-wine-50/70 px-3 py-2.5 text-left text-sm dark:bg-night-line/60 lg:hidden" @click="editMail = true">
            <span class="min-w-0 flex-1 truncate"><span class="muted">Тема: </span>{{ form.subject }}</span>
            <span class="shrink-0 font-semibold text-wine-700 dark:text-wine-300">Изменить</span>
          </button>
          <div :class="editMail ? '' : 'max-lg:hidden'">
          <label class="mt-4 block text-xs font-medium muted">Тема письма</label>
          <input v-model="form.subject" class="input mt-1 h-11 text-sm" maxlength="200" />
          <label class="mt-3 block text-xs font-medium muted">Ваш текст</label>
          <textarea v-model="form.text" rows="4" maxlength="5000" class="input mt-1 h-auto resize-y py-2.5 text-sm" />
          </div>
          <!-- Вид письма: личное (от имени менеджера, обычным текстом) Gmail чаще кладёт во «Входящие», оформленное — в «Промоакции» -->
          <div class="mt-3 grid grid-cols-2 gap-1 rounded-2xl bg-wine-50/70 p-1 text-sm dark:bg-night-line/60">
            <button v-for="o in [{ k: 'personal', l: 'От менеджера' }, { k: 'designed', l: 'Рассылка с фото' }] as const" :key="o.k" type="button"
              class="h-9 rounded-xl font-medium transition" :class="form.style === o.k ? 'bg-white shadow-card dark:bg-night-card' : 'muted'"
              @click="form.style = o.k">{{ o.l }}</button>
          </div>
          <p class="mt-1.5 text-xs leading-snug muted">{{ form.style === 'personal'
            ? 'От вашего имени, в оформлении компании, с вашей подписью — так Gmail чаще кладёт письмо во «Входящие».'
            : 'С баннером и фото новинок — красиво, но Gmail обычно кладёт такие письма в «Промоакции».' }}</p>
          <div class="mt-3 grid grid-cols-2 gap-2">
            <button class="btn-ghost h-10 text-sm" @click="preview"><Icon name="mail" :size="16" />Просмотр</button>
            <button class="btn-ghost h-10 text-sm" :disabled="!comp?.price || !comp?.mail_ready" @click="testOpen = true"><Icon name="send" :size="16" />Тест себе</button>
          </div>
          <button class="btn-primary mt-2 w-full" :disabled="busy || !comp?.recipients || !comp?.price || !comp?.mail_ready || form.subject.trim().length < 3" @click="sendAll">
            <Icon name="send" :size="18" />{{ comp?.recipients ? `Отправить ${comp.recipients} ${plural(comp.recipients, 'клиенту', 'клиентам', 'клиентам')}` : 'Нет получателей' }}
          </button>
          <p v-if="comp && !comp.recipients && contacts.length" class="mt-2 text-center text-xs muted">Включите рассылку хотя бы одному адресу</p>
        </template>
      </section>

      <section v-if="history.length" class="card p-5">
        <div class="flex items-center justify-between gap-3">
          <p class="font-semibold">Прошлые рассылки</p>
          <button class="text-xs font-semibold text-wine-700 underline dark:text-wine-300" @click="clearHistory">Очистить</button>
        </div>
        <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="m in history" :key="m.id">
            <button class="flex w-full items-center gap-3 py-2.5 text-left" @click="openDetail(m)">
              <span class="min-w-0 flex-1">
                <span class="block truncate text-sm font-medium">{{ m.subject }}</span>
                <span class="text-xs muted">{{ dateTime(m.created_at) }}<template v-if="seeAll && m.by"> · {{ m.by }}</template></span>
              </span>
              <span class="shrink-0 text-right text-xs tabular-nums">
                <span class="block font-semibold">{{ m.sent }} из {{ m.total }}</span>
                <span v-if="m.failed" class="text-red-600 dark:text-red-300">ошибок {{ m.failed }}</span>
                <span v-else-if="m.status === 'stopped'" class="muted">остановлена</span>
              </span>
              <Icon name="chevron" :size="16" class="shrink-0 muted" />
            </button>
          </li>
        </ul>
      </section>
    </aside>
  </div>

  <!-- Добавить адреса -->
  <BottomSheet :open="adding" title="Добавить адреса" @close="adding = false">
    <template v-if="!result">
      <textarea v-model="pasted" rows="8" class="input h-auto resize-none py-3 text-sm" placeholder="ivan@mail.ru&#10;Магазин Флора, flora@yandex.ru&#10;или вставьте столбец из Excel" autofocus />
      <select v-if="seeAll && tm" v-model="addFor" class="input mt-3 h-11 text-sm" aria-label="Чей это список">
        <option value="">В мой список</option>
        <option v-for="m in salesStaff(tm)" :key="m.id" :value="String(m.id)">Менеджеру: {{ m.name }}</option>
      </select>
      <button class="btn-primary mt-3 w-full" :disabled="busy || !found" @click="doImport">
        {{ found ? `Добавить ${found} ${plural(found, 'адрес', 'адреса', 'адресов')}` : 'Вставьте почты' }}
      </button>
    </template>
    <template v-else>
      <div class="grid grid-cols-2 gap-2 text-center">
        <div class="rounded-2xl bg-emerald-50 p-4 dark:bg-emerald-900/30"><p class="text-3xl font-bold tabular-nums text-emerald-700 dark:text-emerald-200">{{ result.added }}</p><p class="text-xs muted">добавлено</p></div>
        <div class="rounded-2xl bg-wine-50 p-4 dark:bg-night-line"><p class="text-3xl font-bold tabular-nums">{{ result.already }}</p><p class="text-xs muted">уже были в списке</p></div>
      </div>
      <div v-if="result.taken.length" class="mt-3 rounded-2xl bg-amber-50 p-3 text-sm dark:bg-amber-900/30">
        <p class="font-semibold">У других менеджеров · {{ result.taken.length }}</p>
        <p v-for="t in result.taken.slice(0, 8)" :key="t.email" class="truncate text-xs">{{ t.email }} — {{ t.manager }}</p>
      </div>
      <div v-if="result.invalid_count" class="mt-3 rounded-2xl bg-wine-50 p-3 text-sm dark:bg-night-line">
        <p class="font-semibold">Не нашли почту в {{ result.invalid_count }} {{ plural(result.invalid_count, 'строке', 'строках', 'строках') }}</p>
        <p v-for="(b, i) in result.invalid.slice(0, 5)" :key="i" class="truncate text-xs muted">{{ b }}</p>
      </div>
      <div class="mt-4 grid grid-cols-2 gap-2">
        <button class="btn-ghost" @click="result = null">Добавить ещё</button>
        <button class="btn-primary" @click="adding = false">Готово</button>
      </div>
    </template>
  </BottomSheet>

  <!-- Тест себе -->
  <BottomSheet :open="testOpen" title="Тестовое письмо" @close="testOpen = false">
    <input v-model="testTo" type="email" class="input" placeholder="Ваша почта" />
    <button class="btn-primary mt-3 w-full" :disabled="busy || !testTo.includes('@')" @click="sendTest">Отправить тест</button>
  </BottomSheet>

  <!-- Предпросмотр -->
  <BottomSheet :open="previewOpen" title="Так увидит клиент" wide @close="previewOpen = false">
    <iframe :srcdoc="previewHtml" sandbox="" class="h-[70dvh] w-full rounded-2xl border border-wine-100 bg-white dark:border-night-line" title="Предпросмотр письма" />
  </BottomSheet>

  <!-- Детали рассылки -->
  <BottomSheet :open="!!detail" :title="detail?.subject" @close="detail = null">
    <template v-if="detail">
      <p class="text-sm muted">{{ dateTime(detail.created_at) }} · отправлено {{ detail.sent }} из {{ detail.total }} · перешли {{ detail.recipients.filter((r) => r.visited).length }}</p>
      <ul class="mt-3 divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="r in detail.recipients" :key="r.email" class="flex items-center gap-3 py-2 text-sm">
          <span class="min-w-0 flex-1"><span class="block truncate">{{ r.name || r.email }}</span><span v-if="r.name" class="block truncate text-xs muted">{{ r.email }}</span>
            <span v-if="r.error" class="block text-xs text-red-600 dark:text-red-300">{{ r.error }}</span></span>
          <span v-if="r.visited" class="shrink-0 rounded-full bg-sky-100 px-2 py-0.5 text-[11px] font-semibold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">перешёл</span>
          <span class="shrink-0 text-xs font-semibold" :class="RCPT[r.status].cls">{{ RCPT[r.status].l }}</span>
        </li>
      </ul>
      <button v-if="detail.status !== 'sending'" class="btn-ghost mt-4 w-full text-red-700 dark:text-red-300" @click="removeMailing(detail)">Удалить из истории</button>
    </template>
  </BottomSheet>
</template>
