<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ACCESS_LABEL, adminApi, PROVIDER_LABEL, salesStaff, team as loadTeam, type CustomerRow, type LostCustomer, type Team } from '@/api/admin'
import { dateTime, dayMonth, money, plural } from '@/api/format'
import { callTo, telHref } from '@/composables/telegram'
import Icon from '@/components/Icon.vue'

const router = useRouter()
const q = ref('')
const sort = ref<'recent' | 'orders' | 'spent' | 'name' | 'created'>('recent')
const items = ref<CustomerRow[]>([])
const total = ref(0)
const loading = ref(false)
const tm = ref<Team | null>(null)
// '' — все, 'mine' — мои, 'none' — без менеджера, число — конкретный менеджер
const who = ref<string>('')
const error = ref('')
/** Только ожидающие одобрения регистрации */
const onlyPending = ref(router.currentRoute.value.query.pending === '1')
const pending = ref(0)

async function load(append = false) {
  loading.value = true; error.value = ''
  try {
    const r = await adminApi<{ items: CustomerRow[]; total: number; pending?: number }>('/admin/customers', { query: { access: onlyPending.value ? 'pending' : undefined, q: q.value.trim() || undefined, sort: sort.value, mine: who.value === 'mine' || undefined, unassigned: who.value === 'none' || undefined, manager_id: /^\d+$/.test(who.value) ? who.value : undefined, limit: 30, offset: append ? items.value.length : 0 } })
    items.value = append ? [...items.value, ...r.items] : r.items
    total.value = r.total
    pending.value = r.pending ?? 0
    if (!pending.value && onlyPending.value && !r.items.length) onlyPending.value = false
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
let t: number | undefined
watch(q, () => { clearTimeout(t); t = window.setTimeout(() => load(), 300) })
watch([sort, who, onlyPending], () => load())
// «Пропали»: заказывали регулярно, но давно молчат — им стоит написать первыми
const tab = ref<'all' | 'lost'>(router.currentRoute.value.query.tab === 'lost' ? 'lost' : 'all')
const lost = ref<LostCustomer[] | null>(null)
async function loadLost() {
  try { lost.value = (await adminApi<{ items: LostCustomer[] }>('/admin/customers-lost')).items } catch (e) { error.value = (e as Error).message }
}
watch(tab, (v) => { router.replace({ query: v === 'lost' ? { tab: 'lost' } : {} }) })
onMounted(() => { load(); loadLost(); loadTeam().then((t) => (tm.value = t)).catch(() => {}) })
const initials = (c: CustomerRow) => (c.name || c.company || '?').trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join('').toUpperCase()
</script>

<template>
  <h1 class="h-serif text-3xl">Клиенты</h1>
  <p class="mt-1 text-sm muted">{{ total }} в базе · один клиент — даже если входил разными способами</p>

  <div class="seg mt-4 sm:max-w-sm" role="tablist">
    <button type="button" role="tab" class="seg-item" :class="{ 'seg-on': tab === 'all' }" :aria-selected="tab === 'all'" @click="tab = 'all'">Все</button>
    <button type="button" role="tab" class="seg-item" :class="{ 'seg-on': tab === 'lost' }" :aria-selected="tab === 'lost'" @click="tab = 'lost'">
      Пропали<span v-if="lost?.length" class="seg-badge !bg-amber-500">{{ lost.length }}</span></button>
  </div>

  <template v-if="tab === 'lost'">
    <p class="mt-3 text-sm muted">Заказывали регулярно, но прошло больше двух их обычных промежутков между заказами. Напишите первыми — часто клиент просто забыл.</p>
    <ul v-if="lost?.length" class="mt-3 space-y-2">
      <li v-for="c in lost" :key="c.id" class="card p-4">
        <RouterLink :to="`/admin/customers/${c.id}`" class="block">
          <p class="truncate font-semibold">{{ c.name || 'Без имени' }}<span v-if="c.company" class="font-normal muted"> · {{ c.company }}</span></p>
          <p class="mt-0.5 text-sm"><span class="font-semibold text-amber-700 dark:text-amber-300">молчит {{ c.days_since }} {{ plural(c.days_since, 'день', 'дня', 'дней') }}</span>
            <span class="muted"> · обычно раз в {{ c.usual_days }} {{ plural(c.usual_days, 'день', 'дня', 'дней') }}</span></p>
          <p class="mt-0.5 text-xs muted">{{ c.orders }} {{ plural(c.orders, 'заказ', 'заказа', 'заказов') }} на {{ money(c.spent) }} · последний {{ dayMonth(c.last_order_at) }}<template v-if="c.manager"> · 👤 {{ c.manager }}</template></p>
        </RouterLink>
        <div class="mt-3 grid grid-cols-2 gap-2">
          <RouterLink :to="`/admin/chats/${c.id}`" class="btn-primary h-10 text-sm"><Icon name="chat" :size="16" />Написать</RouterLink>
          <a v-if="c.phone" :href="telHref(c.phone)" class="btn-ghost h-10 text-sm" @click="callTo($event, c.phone)"><Icon name="phone" :size="16" />Позвонить</a>
        </div>
      </li>
    </ul>
    <div v-else-if="lost" class="card mt-3 px-6 py-12 text-center">
      <Icon name="users" :size="36" class="mx-auto text-wine-300" />
      <p class="mt-3 font-semibold">Все на связи</p>
      <p class="mt-1 text-sm muted">Пропавших постоянных клиентов нет.</p>
    </div>
  </template>
  <template v-else>

  <div class="mt-5 grid grid-cols-1 gap-2" :class="tm?.me.senior ? 'sm:grid-cols-[minmax(0,1fr)_auto_auto]' : 'sm:grid-cols-[minmax(0,1fr)_auto]'">
    <label class="relative">
      <Icon name="search" :size="18" class="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 muted" />
      <input v-model="q" class="input h-11 pl-11" placeholder="Имя, телефон, компания, email, @telegram" />
    </label>
    <select v-if="tm?.me.senior" v-model="who" class="input h-11 sm:w-52" aria-label="Менеджер">
      <option value="">Все клиенты</option>
      <option value="mine">Мои клиенты</option>
      <option value="none">Без менеджера</option>
      <option v-for="m in salesStaff(tm)" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
    </select>
    <select v-model="sort" class="input h-11 sm:w-56" aria-label="Сортировка">
      <option value="recent">Недавняя активность</option>
      <option value="orders">Больше заказов</option>
      <option value="spent">Больше сумма</option>
      <option value="name">По имени</option>
      <option value="created">Новые клиенты</option>
    </select>
  </div>
  <div v-if="pending || onlyPending" class="mt-3 flex flex-wrap gap-2">
    <button class="chip h-9 gap-1.5 px-3 text-sm" :class="onlyPending ? 'chip-active' : 'bg-amber-50 text-amber-900 dark:bg-amber-900/30 dark:text-amber-100'" @click="onlyPending = !onlyPending">
      <Icon name="clock" :size="16" />Ждут одобрения · {{ pending }}
    </button>
  </div>
  <p v-if="error" class="card mt-4 p-4 text-sm">{{ error }}</p>

  <div class="card mt-4 overflow-hidden">
    <ul class="divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="c in items" :key="c.id">
        <button class="flex w-full items-center gap-3 px-4 py-3 text-left transition hover:bg-wine-50/50 dark:hover:bg-night-line/40" @click="router.push(`/admin/customers/${c.id}`)">
          <span class="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-wine-100 text-sm font-bold text-wine-800 dark:bg-wine-900 dark:text-wine-100">{{ initials(c) }}</span>
          <div class="min-w-0 flex-1">
            <p class="truncate font-semibold">{{ c.name || 'Без имени' }}<span v-if="c.company" class="font-normal muted"> · {{ c.company }}</span></p>
            <p class="truncate text-xs muted">
              <span class="tabular-nums">{{ c.phone || c.email || '—' }}</span>
              <template v-if="c.identities.telegram?.username"> · @{{ c.identities.telegram.username }}</template>
            </p>
            <div class="mt-1 flex flex-wrap gap-1">
              <span v-if="c.access && c.access !== 'approved'" class="rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="c.access === 'pending' ? 'bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-100' : 'bg-red-50 text-red-800 dark:bg-red-900/30 dark:text-red-200'">{{ ACCESS_LABEL[c.access] }}</span>
              <span v-for="(_, p) in c.identities" :key="p" class="rounded-full bg-wine-50 px-2 py-0.5 text-[10px] font-semibold text-wine-800 dark:bg-night-line dark:text-wine-200">{{ PROVIDER_LABEL[p] ?? p }}</span>
              <span v-if="tm?.me.senior" class="rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="c.manager ? 'bg-sky-50 text-sky-800 dark:bg-sky-900/30 dark:text-sky-200' : 'bg-amber-50 text-amber-800 dark:bg-amber-900/30 dark:text-amber-200'">{{ c.manager ? '👤 ' + c.manager : 'без менеджера' }}</span>
            </div>
          </div>
          <div class="shrink-0 text-right">
            <p class="text-sm font-semibold tabular-nums">{{ money(c.spent) }}</p>
            <p class="text-xs tabular-nums muted">{{ c.orders }} заказ.</p>
            <p class="hidden text-[11px] muted sm:block">{{ c.last_order_at ? 'посл. ' + dateTime(c.last_order_at) : 'с ' + dateTime(c.created_at) }}</p>
          </div>
        </button>
      </li>
    </ul>
    <p v-if="!loading && !items.length" class="px-6 py-14 text-center text-sm muted">Клиентов не найдено. Клиент появляется после первого входа на сайт или в Mini App.</p>
  </div>
  <button v-if="items.length < total" class="btn-ghost mx-auto mt-4 flex" :disabled="loading" @click="load(true)">Показать ещё</button>
  </template>
</template>
