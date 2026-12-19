<script setup lang="ts">
// Разработчик: все аккаунты базы — клиенты и сотрудники. Правка, удаление, способы входа, сессии.
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { ApiError } from '@/api/client'
import { dateTime } from '@/api/format'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'

type Role = 'developer' | 'owner' | 'admin' | 'manager' | 'purchasing' | 'storekeeper'
interface StaffB { id: number; role: Role; role_label: string; is_active: boolean; email: string; name: string; telegram_id: string | null; last_login_at: string | null; sessions?: number }
interface Row {
  key: string; customer_id: number | null; staff: StaffB | null; name: string; email: string | null; phone: string | null; company: string | null
  logins: { provider: string; label: string; uid: string; username: string | null }[]; orders: number; manager: string | null
  created_at: string | null; last_seen_at: string | null
}
interface Ident { id: number; provider: string; provider_label: string; uid: string; username: string | null; name: string | null; verified: boolean; has_password: boolean; created_at: string }
interface Detail {
  customer_id?: number; name?: string; email?: string | null; phone?: string | null; company?: string | null; notes?: string | null
  manager_id?: number | null; created_at?: string; last_seen_at?: string | null; identities?: Ident[]; orders?: number; sessions?: number
  staff: StaffB | null
}

const ROLE_OPTS: { v: Role; l: string }[] = [
  { v: 'manager', l: 'Менеджер' }, { v: 'admin', l: 'Старший менеджер' }, { v: 'purchasing', l: 'Закупка' }, { v: 'storekeeper', l: 'Кладовщик' },
  { v: 'owner', l: 'Владелец' }, { v: 'developer', l: 'Разработчик' }]

const q = ref('')
const kind = ref<'all' | 'clients' | 'staff'>('all')
const items = ref<Row[]>([])
const total = ref(0)
const counts = ref({ all: 0, clients: 0, staff: 0 })
const managers = ref<{ id: number; name: string }[]>([])
const meId = ref(0)
const loading = ref(false)
const error = ref('')

async function load(more = false) {
  loading.value = true; error.value = ''
  try {
    const r = await adminApi<{ items: Row[]; total: number; counts: typeof counts.value; managers: typeof managers.value; me: number }>(
      '/admin/dev/users', { query: { q: q.value, kind: kind.value, limit: 50, offset: more ? items.value.filter((x) => x.customer_id).length : 0 } })
    items.value = more ? [...items.value, ...r.items] : r.items
    total.value = r.total; counts.value = r.counts; managers.value = r.managers; meId.value = r.me
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
let t: number | undefined
watch(q, () => { clearTimeout(t); t = window.setTimeout(() => load(), 300) })
watch(kind, () => load())
onMounted(() => load())

// ---------- карточка
const open = ref(false)
const cur = ref<Row | null>(null)
const d = ref<Detail | null>(null)
const busy = ref(false)
const msg = reactive<{ ok?: string; err?: string }>({})
const form = reactive({ name: '', email: '', phone: '', company: '', notes: '', manager_id: '' as string | number })
const sform = reactive({ name: '', email: '', role: 'manager' as Role, telegram_id: '', is_active: true })
const pwd = ref('')
const del = reactive({ orders: false, staff: false })

const isSelf = computed(() => !!d.value?.staff && d.value.staff.id === meId.value)
const path = computed(() => cur.value?.customer_id ? `/admin/dev/users/c/${cur.value.customer_id}` : `/admin/dev/users/s/${cur.value?.staff?.id}`)

function fill(x: Detail) {
  d.value = x
  Object.assign(form, { name: x.name ?? '', email: x.email ?? '', phone: x.phone ?? '', company: x.company ?? '', notes: x.notes ?? '', manager_id: x.manager_id ?? '' })
  if (x.staff) Object.assign(sform, { name: x.staff.name ?? '', email: x.staff.email, role: x.staff.role, telegram_id: x.staff.telegram_id ?? '', is_active: x.staff.is_active })
}
async function show(r: Row) {
  cur.value = r; d.value = null; open.value = true; msg.ok = msg.err = undefined; pwd.value = ''; del.orders = del.staff = false
  try { fill(await adminApi<Detail>(path.value)) } catch (e) { msg.err = (e as Error).message }
}
async function act(fn: () => Promise<unknown>, ok?: string) {
  busy.value = true; msg.ok = msg.err = undefined
  try { await fn(); if (ok) msg.ok = ok } catch (e) { msg.err = e instanceof ApiError ? e.message : (e as Error).message } finally { busy.value = false }
}
const saveCustomer = () => act(async () => {
  const body: Record<string, unknown> = { name: form.name, phone: form.phone, company: form.company, notes: form.notes }
  if (form.email.trim()) body.email = form.email.trim(); else body.clear_email = true
  if (form.manager_id === '') body.clear_manager = true; else body.manager_id = Number(form.manager_id)
  fill(await adminApi<Detail>(path.value, { method: 'PATCH', body }))
  load()
}, 'Сохранено')
const saveStaff = () => act(async () => {
  if (!d.value?.staff) return
  await adminApi(`/admin/dev/users/s/${d.value.staff.id}`, { method: 'PATCH', body: { ...sform } })
  fill(await adminApi<Detail>(path.value))
  load()
}, 'Сотрудник сохранён')
const unlink = (i: Ident) => {
  if (!confirm(`Отвязать ${i.provider_label} ${i.username ? '@' + i.username : i.uid}? Войти им в этот аккаунт будет нельзя.`)) return
  act(async () => { fill(await adminApi<Detail>(`${path.value}/identities/${i.id}`, { method: 'DELETE' })); load() }, 'Способ входа отвязан')
}
const setPwd = () => act(async () => {
  await adminApi(`${path.value}/password`, { method: 'POST', body: { password: pwd.value } }); pwd.value = ''
}, 'Пароль изменён, все сессии аккаунта закрыты')
const logoutAll = () => act(async () => {
  const r = await adminApi<{ sessions: number }>(`${path.value}/logout`, { method: 'POST' })
  msg.ok = `Закрыто сессий: ${r.sessions}`
  fill(await adminApi<Detail>(path.value))
})
function remove() {
  const who = cur.value?.name || d.value?.staff?.email || 'пользователя'
  const what = cur.value?.customer_id
    ? `Удалить аккаунт «${who}» навсегда?${del.orders ? ` Вместе с заказами (${d.value?.orders}).` : ''}${del.staff ? ' И сотрудника тоже.' : ''}`
    : `Удалить сотрудника «${who}» навсегда? История заказов сохранится.`
  if (!confirm(what)) return
  act(async () => {
    if (cur.value?.customer_id) await adminApi(path.value, { method: 'DELETE', query: { with_orders: del.orders, with_staff: del.staff } })
    else await adminApi(path.value, { method: 'DELETE' })
    open.value = false
    load()
  })
}
const loginText = (l: Row['logins'][number]) => l.provider === 'telegram' ? (l.username ? '@' + l.username : 'TG ' + l.uid) : l.provider === 'email' ? l.uid : `${l.label} ${l.username || l.uid}`
const roleClass = (r: Role) => r === 'developer' ? 'bg-violet-100 text-violet-800 dark:bg-violet-900/40 dark:text-violet-200'
  : r === 'owner' ? 'bg-wine-700 text-white' : r === 'admin' ? 'bg-wine-100 text-wine-800 dark:bg-night-line dark:text-wine-200'
  : 'bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-200'
</script>

<template>
  <div class="flex flex-wrap items-end justify-between gap-3">
    <div>
      <h1 class="h-serif text-3xl">Пользователи</h1>
      <p class="mt-1 text-sm muted">Все аккаунты: клиенты и сотрудники.</p>
    </div>
  </div>

  <div class="mt-5 flex flex-wrap items-center gap-2">
    <label class="relative min-w-0 flex-1 basis-64">
      <Icon name="search" :size="18" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 muted" />
      <input v-model="q" class="input h-11 pl-10" placeholder="Имя, телефон, email, @username, Telegram ID, № аккаунта" />
    </label>
    <div class="flex gap-2">
      <button v-for="k in (['all', 'clients', 'staff'] as const)" :key="k" class="chip h-9" :class="kind === k ? 'chip-active' : ''" @click="kind = k">
        {{ { all: 'Все', clients: 'Клиенты', staff: 'Сотрудники' }[k] }} · {{ counts[k] }}
      </button>
    </div>
  </div>
  <p v-if="error" class="mt-3 text-sm font-medium text-red-700 dark:text-red-300">{{ error }}</p>

  <ul class="mt-4 grid grid-cols-1 gap-2">
    <li v-for="r in items" :key="r.key" class="min-w-0">
      <button class="card flex w-full items-start gap-3 p-3 text-left sm:p-4 transition hover:ring-1 hover:ring-wine-200 dark:hover:ring-wine-900" @click="show(r)">
        <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-sm font-bold text-wine-700 dark:bg-night-line dark:text-wine-200">
          {{ (r.name || r.email || '?').trim().charAt(0).toUpperCase() || '?' }}
        </span>
        <span class="min-w-0 flex-1">
          <span class="flex flex-wrap items-center gap-x-2 gap-y-1">
            <b class="truncate">{{ r.name || 'Без имени' }}</b>
            <span class="text-xs muted max-sm:hidden">{{ r.customer_id ? '#' + r.customer_id : 'без аккаунта сайта' }}</span>
            <span v-if="r.staff" class="rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="roleClass(r.staff.role)">{{ r.staff.role_label }}</span>
            <span v-if="r.staff && !r.staff.is_active" class="rounded-full bg-zinc-200 px-2 py-0.5 text-[11px] font-semibold text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200">доступ отключён</span>
            <span v-if="r.staff?.id === meId" class="text-xs font-semibold text-wine-700 dark:text-wine-300">это вы</span>
          </span>
          <span class="mt-1 flex flex-wrap gap-1.5">
            <span v-for="l in r.logins" :key="l.provider + l.uid" class="rounded-full bg-wine-50/70 px-2 py-0.5 text-xs dark:bg-night-line">{{ loginText(l) }}</span>
            <span v-if="r.phone" class="rounded-full bg-wine-50/70 px-2 py-0.5 text-xs dark:bg-night-line">{{ r.phone }}</span>
            <span v-if="r.email && !r.logins.some((l) => l.uid === r.email)" class="rounded-full bg-wine-50/70 px-2 py-0.5 text-xs dark:bg-night-line">{{ r.email }}</span>
          </span>
          <span class="mt-1 line-clamp-1 text-xs muted">{{ [
            r.orders ? `заказов: ${r.orders}` : '', r.manager ? `менеджер ${r.manager}` : '',
            r.last_seen_at ? `был ${dateTime(r.last_seen_at)}` : r.created_at ? `создан ${dateTime(r.created_at)}` : '',
          ].filter(Boolean).join(' · ') }}</span>
        </span>
        <Icon name="chevron" :size="18" class="mt-2 shrink-0 muted" />
      </button>
    </li>
  </ul>
  <p v-if="!loading && !items.length" class="mt-8 text-center text-sm muted">Никого не нашлось</p>
  <button v-if="items.filter((x) => x.customer_id).length < total - items.filter((x) => !x.customer_id).length" class="btn-ghost mx-auto mt-4 flex h-10 text-sm" :disabled="loading" @click="load(true)">Показать ещё</button>

  <BottomSheet :open="open" :title="cur?.name || cur?.staff?.email || 'Пользователь'" wide @close="open = false">
    <p v-if="!d && !msg.err" class="py-6 text-center text-sm muted">Загрузка…</p>
    <div v-if="d" class="grid gap-4 pb-2">
      <p class="text-xs muted">
        <template v-if="d.customer_id">Аккаунт #{{ d.customer_id }} · создан {{ dateTime(d.created_at!) }}<template v-if="d.last_seen_at"> · был {{ dateTime(d.last_seen_at) }}</template> · заказов {{ d.orders }} · активных сессий {{ d.sessions }}</template>
        <template v-else>Сотрудник без аккаунта сайта · сессий {{ d.staff?.sessions }}</template>
      </p>

      <!-- Профиль клиента -->
      <form v-if="d.customer_id" class="grid gap-2 sm:grid-cols-2" @submit.prevent="saveCustomer">
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Имя</span><input v-model="form.name" class="input h-10" maxlength="200" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Телефон</span><input v-model="form.phone" class="input h-10" inputmode="tel" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Email для связи</span><input v-model="form.email" class="input h-10" type="email" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Компания</span><input v-model="form.company" class="input h-10" maxlength="200" /></label>
        <label class="block sm:col-span-2"><span class="mb-1 block text-xs font-medium muted">Менеджер клиента</span>
          <select v-model="form.manager_id" class="input h-10 py-0"><option value="">— без менеджера (идёт старшим) —</option><option v-for="m in managers" :key="m.id" :value="m.id">{{ m.name }}</option></select></label>
        <label class="block sm:col-span-2"><span class="mb-1 block text-xs font-medium muted">Заметка</span><textarea v-model="form.notes" class="input min-h-[64px] py-2" maxlength="5000" /></label>
        <button class="btn-primary h-10 text-sm sm:col-span-2" :disabled="busy">Сохранить профиль</button>
      </form>

      <!-- Способы входа -->
      <section v-if="d.identities" class="rounded-2xl border border-wine-100 p-4 dark:border-night-line">
        <p class="text-sm font-semibold">Способы входа</p>
        <p v-if="!d.identities.length" class="mt-1 text-xs muted">Нет — войти в этот аккаунт нельзя</p>
        <ul class="mt-2 grid gap-2">
          <li v-for="i in d.identities" :key="i.id" class="flex items-center gap-2 text-sm">
            <span class="min-w-0 flex-1 truncate"><b>{{ i.provider_label }}</b> · {{ i.username ? '@' + i.username : i.uid }}<span v-if="i.provider === 'telegram' && i.username" class="muted"> · ID {{ i.uid }}</span><span v-if="i.provider === 'email'" class="muted"> · {{ i.has_password ? 'с паролем' : 'без пароля' }}{{ i.verified ? '' : ', не подтверждён' }}</span></span>
            <button class="btn-ghost h-8 px-3 text-xs" :disabled="busy" @click="unlink(i)">Отвязать</button>
          </li>
        </ul>
        <form v-if="d.identities.some((i) => i.provider === 'email')" class="mt-3 flex gap-2" @submit.prevent="setPwd">
          <input v-model="pwd" type="password" autocomplete="new-password" class="input h-10 flex-1 text-sm" placeholder="Новый пароль для email (от 10 символов)" />
          <button class="btn-ghost h-10 text-sm" :disabled="busy || pwd.length < 10">Задать</button>
        </form>
      </section>

      <!-- Сотрудник -->
      <section v-if="d.staff" class="rounded-2xl border border-wine-100 p-4 dark:border-night-line">
        <p class="text-sm font-semibold">Сотрудник<template v-if="isSelf"> · это вы</template></p>
        <form class="mt-2 grid gap-2 sm:grid-cols-2" @submit.prevent="saveStaff">
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Имя в админке</span><input v-model="sform.name" class="input h-10" maxlength="200" /></label>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Email сотрудника</span><input v-model="sform.email" class="input h-10" type="email" /></label>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Роль</span>
            <select v-model="sform.role" class="input h-10 py-0" :disabled="isSelf"><option v-for="o in ROLE_OPTS" :key="o.v" :value="o.v">{{ o.l }}</option></select></label>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Telegram ID (уведомления)</span><input v-model="sform.telegram_id" class="input h-10 font-mono text-sm" inputmode="numeric" placeholder="не подключён" /></label>
          <label class="flex items-center gap-2 text-sm sm:col-span-2"><input v-model="sform.is_active" type="checkbox" class="h-5 w-5 accent-wine-700" :disabled="isSelf" />Доступ к управлению включён</label>
          <button class="btn-primary h-10 text-sm sm:col-span-2" :disabled="busy">Сохранить сотрудника</button>
        </form>
        <p class="mt-2 text-xs muted"><template v-if="d.staff.last_login_at">Входил {{ dateTime(d.staff.last_login_at) }}</template><template v-else>Ещё не входил</template> · сессий {{ d.staff.sessions ?? 0 }}</p>
      </section>

      <p v-if="msg.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.err }}</p>
      <p v-if="msg.ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.ok }}</p>

      <!-- Опасные действия -->
      <section v-if="!isSelf" class="rounded-2xl border border-red-200 p-4 dark:border-red-900/60">
        <p class="text-sm font-semibold text-red-700 dark:text-red-300">Опасная зона</p>
        <button class="btn-ghost mt-2 h-10 w-full text-sm" :disabled="busy" @click="logoutAll"><Icon name="logout" :size="16" />Выйти на всех устройствах</button>
        <template v-if="d.customer_id">
          <label v-if="d.orders" class="mt-3 flex items-center gap-2 text-sm"><input v-model="del.orders" type="checkbox" class="h-5 w-5 accent-red-700" />Удалить вместе с заказами ({{ d.orders }})</label>
          <label v-if="d.staff" class="mt-2 flex items-center gap-2 text-sm"><input v-model="del.staff" type="checkbox" class="h-5 w-5 accent-red-700" />Удалить и сотрудника (иначе останется сотрудником без аккаунта сайта)</label>
          <p v-if="d.orders && !del.orders" class="mt-2 text-xs muted">Пока у аккаунта есть заказы, удалить его можно только вместе с ними.</p>
        </template>
        <button class="btn mt-3 h-10 w-full bg-red-700 text-sm font-semibold text-white hover:bg-red-800 disabled:opacity-50" :disabled="busy || (!!d.customer_id && !!d.orders && !del.orders)" @click="remove">
          <Icon name="trash" :size="16" />{{ d.customer_id ? 'Удалить аккаунт' : 'Удалить сотрудника' }}
        </button>
      </section>
    </div>
  </BottomSheet>
</template>
