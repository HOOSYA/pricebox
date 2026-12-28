<script setup lang="ts">
// Чаты: все диалоги с клиентами в одном месте. Слева — список, в центре — переписка,
// справа — клиент и его заказы (заказ открывается панелью, не уходя из чата).
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { ORDER_STATUS, type ChatMessage, type ChatOrder, type OrderStatus, type OrgChats, type OrgInfo, type OrgThread } from '@/api/types'
import { dayMonth, money } from '@/api/format'
import { useLive } from '@/composables/live'
import { lockScroll } from '@/composables/keyboard'
import { callTo, telHref } from '@/composables/telegram'
import Icon from '@/components/Icon.vue'
import Avatar from '@/components/Avatar.vue'
import ChatThread from '@/components/ChatThread.vue'
import OrderDrawer from '@/components/admin/OrderDrawer.vue'
import SlideOver from '@/components/SlideOver.vue'
import OrgThreads from '@/components/OrgThreads.vue'

interface Conv {
  customer: { id: number; name: string | null; company: string | null; phone: string | null; manager: string | null; avatar?: string | null }
  last: ChatMessage | null; unread: number; active: ChatOrder[]
  /** ИП — одна запись на организацию (на владельце), внутри — общий чат и ветки заказов */
  org: { id: number; name: string; points: number; members: number } | null
}
interface Detail {
  customer: { id: number; name: string | null; company: string | null; phone: string | null; email: string | null; manager: string | null; channels: string[]; avatar?: string | null }
  stats: { orders: number; spent: number }
  orders: { id: number; number: number; status: OrderStatus; total: number; created_at: string; desired_date: string | null; items: number; messages: number }[]
  default_order: number | null
  org: (OrgChats & OrgInfo) | null
}
const route = useRoute()
const router = useRouter()
const list = ref<Conv[]>([])
const unreadTotal = ref(0)
const q = ref('')
const filter = ref<'all' | 'unread' | 'mine'>(route.query.filter === 'unread' ? 'unread' : 'all')
const loading = ref(false)
const cid = computed(() => (route.params.cid ? Number(route.params.cid) : null))
const detail = ref<Detail | null>(null)
const drawer = ref<number | null>(null)
const panel = ref(false) // заказы клиента на узком экране
// ИП: 0 — общий чат организации, иначе id заказа (ветка)
const thread = ref(Number(route.query.thread) || 0)
const org = computed(() => detail.value?.org ?? null)
async function toggleCommon(t: OrgThread, on: boolean) {
  await adminApi(`/admin/chats/orders/${t.id}/mode`, { method: 'PATCH', body: { in_common: on } })
  await loadDetail()
}
const pointTitle = (id: number) => org.value?.points.find((p) => p.id === id)?.title || org.value?.points.find((p) => p.id === id)?.address || ''

const hasMore = ref(false)
async function loadList(more = false) {
  loading.value = true
  try {
    // при обновлении держим уже подгруженную длину списка
    const limit = more ? 40 : Math.min(100, Math.max(40, list.value.length))
    const r = await adminApi<{ items: Conv[]; unread_total: number; has_more: boolean }>('/admin/chats', {
      query: { q: q.value.trim() || undefined, filter: filter.value, limit, offset: more ? list.value.length : 0 } })
    list.value = more ? [...list.value, ...r.items.filter((c) => !list.value.some((x) => x.customer.id === c.customer.id))] : r.items
    unreadTotal.value = r.unread_total; hasMore.value = r.has_more
  } finally { loading.value = false }
}
// первый клиент без переписки — над ним подпись раздела
const firstQuiet = computed(() => list.value.findIndex((c) => !c.last))
async function loadDetail() {
  if (!cid.value) { detail.value = null; return }
  try { detail.value = await adminApi<Detail>(`/admin/chats/${cid.value}`) } catch { detail.value = null }
}
let t: number | undefined
watch(q, () => { clearTimeout(t); t = window.setTimeout(() => loadList(), 250) })
watch(filter, () => loadList())
watch(cid, () => { panel.value = false; thread.value = Number(route.query.thread) || 0; loadDetail() })
watch(() => route.query.thread, (v) => { if (v !== undefined) thread.value = Number(v) || 0 })
onMounted(() => { loadList(); loadDetail() })
let lt: number | undefined
useLive('/admin/events', true, (e) => {
  clearTimeout(lt)
  lt = window.setTimeout(() => { loadList(); if (org.value || (e.kind !== 'message' && e.kind !== 'read')) loadDetail() }, 300)
})
// Открыт диалог — страница под ним не прокручивается (iPhone иначе уводит поле ввода за клавиатуру)
let locked = false
const setLock = (on: boolean) => { if (on !== locked) { locked = on; lockScroll(on) } }
watch(cid, (v) => setLock(!!v), { immediate: true })
onUnmounted(() => { clearTimeout(lt); setLock(false) })

const activeOrders = computed<ChatOrder[]>(() => (detail.value?.orders ?? []).filter((o) => !['done', 'cancelled'].includes(o.status)).map(({ id, number, status }) => ({ id, number, status })))
const open = (id: number) => router.push(`/admin/chats/${id}`)
const TIME = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' })
function when(iso: string) {
  const d = new Date(iso), now = new Date()
  return d.toDateString() === now.toDateString() ? TIME.format(d) : dayMonth(iso).replace(/^0/, '')
}
function preview(c: Conv) {
  const m = c.last
  if (!m) return 'Нет сообщений — начните переписку'
  const who = m.author === 'staff' ? (m.by ? `${m.by}: ` : 'Вы: ') : m.who ? `${m.who}: ` : ''
  return who + (m.text || (m.attachments?.length ? 'Фото' : ''))
}
const current = computed(() => list.value.find((c) => c.customer.id === cid.value))
// из чата человека ИП подсвечиваем запись организации (она на владельце)
const isCurrent = (c: Conv) => c.customer.id === cid.value || (!!c.org && c.org.id === org.value?.id)
</script>

<template>
  <div class="-mx-4 -mt-4 sm:-mx-8 sm:-my-6 lg:h-[100dvh]">
    <div class="grid h-full grid-cols-1 lg:grid-cols-[340px_minmax(0,1fr)] xl:grid-cols-[340px_minmax(0,1fr)_320px]">
      <!-- Список диалогов -->
      <section class="flex min-h-0 min-w-0 flex-col border-wine-100 dark:border-night-line lg:border-r" :class="cid ? 'hidden lg:flex' : 'flex'">
        <div class="space-y-3 px-4 pb-3 pt-4 sm:px-5 lg:pt-6">
          <div class="flex items-center justify-between gap-3">
            <h1 class="h-serif text-3xl">Чаты</h1>
            <span v-if="unreadTotal" class="rounded-full bg-wine-700 px-2.5 py-1 text-xs font-bold text-white">{{ unreadTotal }} непрочит.</span>
          </div>
          <label class="relative block">
            <Icon name="search" :size="18" class="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 muted" />
            <input v-model="q" type="search" class="input h-11 pl-11" placeholder="Клиент, компания, телефон" />
          </label>
          <div class="flex gap-1.5">
            <button v-for="f in ([['all', 'Все'], ['unread', 'Непрочитанные'], ['mine', 'Мои']] as const)" :key="f[0]" type="button" class="chip h-8 px-3 text-xs" :class="filter === f[0] ? 'chip-active' : ''" @click="filter = f[0]">{{ f[1] }}</button>
          </div>
        </div>
        <ul class="nice-scroll min-h-0 flex-1 overflow-y-auto px-2 pb-4 sm:px-3">
          <li v-for="(c, i) in list" :key="c.customer.id">
            <p v-if="i === firstQuiet" class="px-3 pb-1.5 text-[11px] font-semibold uppercase tracking-wide muted" :class="i ? 'mt-4 border-t border-wine-100 pt-4 dark:border-night-line' : 'pt-2'">
              Клиенты без переписки</p>
            <button type="button" class="flex w-full items-start gap-3 rounded-2xl px-3 py-3 text-left transition"
              :class="isCurrent(c) ? 'bg-wine-700 text-white' : 'hover:bg-wine-50 dark:hover:bg-night-line'" @click="open(c.customer.id)">
              <Avatar :name="c.customer.name" :src="c.customer.avatar" :id="c.customer.id" :size="44" :active="isCurrent(c)" />
              <span class="min-w-0 flex-1">
                <span class="flex items-baseline gap-2">
                  <span class="min-w-0 flex-1 truncate font-semibold">
                    <span v-if="c.org" class="mr-1 rounded bg-wine-100 px-1 text-[10px] font-bold text-wine-800 dark:bg-night-line dark:text-wine-100">ИП</span>{{ c.org ? c.org.name : c.customer.name || 'Без имени' }}</span>
                  <span v-if="c.last" class="shrink-0 text-[11px]" :class="isCurrent(c) ? 'text-white/70' : 'muted'">{{ when(c.last.at) }}</span>
                </span>
                <span class="block truncate text-xs" :class="isCurrent(c) ? 'text-white/70' : 'muted'">{{ c.org ? `${c.org.points} адр. · ${c.org.members} чел. · ${c.customer.name || ''}` : c.customer.company || c.customer.phone }}</span>
                <span class="mt-1 flex items-center gap-2">
                  <span class="min-w-0 flex-1 truncate text-sm" :class="isCurrent(c) ? 'text-white/90' : c.unread ? 'font-medium text-ink dark:text-wine-50' : 'muted'">{{ preview(c) }}</span>
                  <span v-if="c.unread && !isCurrent(c)" class="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-wine-700 px-1.5 text-[11px] font-bold text-white">{{ c.unread }}</span>
                </span>
                <span v-if="c.active.length" class="mt-1.5 flex flex-wrap gap-1">
                  <span v-for="o in c.active.slice(0, 3)" :key="o.id" class="rounded-full px-2 py-0.5 text-[10px] font-semibold"
                    :class="isCurrent(c) ? 'bg-white/15 text-white' : ORDER_STATUS[o.status].cls">№{{ o.number }} · {{ ORDER_STATUS[o.status].label }}</span>
                </span>
              </span>
            </button>
          </li>
          <li v-if="hasMore" class="px-3 pt-2">
            <button type="button" class="btn-ghost h-10 w-full text-sm" :disabled="loading" @click="loadList(true)">Показать ещё</button>
          </li>
          <li v-if="!loading && !list.length" class="px-4 py-12 text-center text-sm muted">
            {{ q ? 'Никого не нашли' : filter === 'unread' ? 'Все сообщения прочитаны' : 'Клиентов пока нет' }}
          </li>
        </ul>
      </section>

      <!-- Переписка -->
      <section v-if="cid" class="vv-fit fixed inset-0 z-50 flex min-h-0 flex-col bg-cream dark:bg-night lg:static lg:z-auto">
        <header class="flex shrink-0 items-center gap-3 border-b border-wine-100 bg-white/80 px-3 py-2.5 backdrop-blur dark:border-night-line dark:bg-night-card/80 sm:px-5" :style="{ paddingTop: 'max(var(--safe-top), 10px)' }">
          <button type="button" class="grid h-10 w-10 shrink-0 place-items-center rounded-full hover:bg-wine-50 dark:hover:bg-night-line lg:hidden" aria-label="К списку" @click="router.push('/admin/chats')"><Icon name="back" /></button>
          <Avatar :name="detail?.customer.name ?? current?.customer.name ?? null" :src="detail?.customer.avatar ?? current?.customer.avatar" :id="cid" :size="40" />
          <div class="min-w-0 flex-1">
            <p class="truncate font-semibold">{{ org ? org.name : detail?.customer.name || current?.customer.name || 'Клиент' }}</p>
            <p class="truncate text-xs muted"><template v-if="org">{{ org.points.length }} адр. · {{ org.members?.length ?? 0 }} чел.</template><template v-else>{{ detail?.customer.company }}</template><template v-if="detail?.customer.manager"> · менеджер {{ detail.customer.manager }}</template></p>
          </div>
          <a v-if="detail?.customer.phone" :href="telHref(detail.customer.phone)" class="grid h-10 w-10 shrink-0 place-items-center rounded-full text-wine-700 hover:bg-wine-50 dark:text-wine-200 dark:hover:bg-night-line" aria-label="Позвонить" @click="callTo($event, detail.customer.phone)"><Icon name="phone" :size="19" /></a>
          <button type="button" class="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-full bg-wine-50 px-3.5 text-sm font-semibold text-wine-800 hover:bg-wine-100 dark:bg-night-line dark:text-wine-100 xl:hidden" @click="panel = true">
            <Icon name="list" :size="16" />Заказы<span v-if="activeOrders.length" class="rounded-full bg-wine-700 px-1.5 text-[11px] text-white">{{ activeOrders.length }}</span>
          </button>
        </header>
        <OrgThreads v-if="org" v-model="thread" :org="org" can-toggle @toggle="toggleCommon" @open="(id) => (drawer = id)" />
        <ChatThread class="min-h-0 flex-1" staff :customer-id="cid" :client-name="detail?.customer?.name" :orders="activeOrders" :default-order="detail?.default_order ?? null"
          :thread="org ? thread : undefined" :org-id="org?.id" :placeholder="org ? (thread ? 'Сообщение в ветку заказа' : 'Сообщение в общий чат ИП — увидят все адреса') : undefined"
          @open-order="(id) => (drawer = id)" @read="loadList(); org && loadDetail()" />
      </section>
      <section v-else class="hidden place-items-center lg:grid">
        <div class="max-w-sm px-6 text-center">
          <span class="mx-auto grid h-16 w-16 place-items-center rounded-full bg-wine-50 text-wine-600 dark:bg-night-line dark:text-wine-200"><Icon name="chat" :size="28" /></span>
          <p class="mt-4 font-semibold">Выберите диалог</p>
          <p class="mt-1 text-sm muted">Вся переписка с клиентом — в одном окне: с сайта, из Telegram и MAX. Сообщения по заказу помечены его номером и сохраняются вместе с заказом.</p>
        </div>
      </section>

      <!-- Клиент и заказы (широкий экран) -->
      <aside v-if="cid" class="hidden min-h-0 border-l border-wine-100 dark:border-night-line xl:block">
        <div class="nice-scroll h-full overflow-y-auto p-5">
          <template v-if="detail">
            <div class="text-center">
              <Avatar class="mx-auto" :name="detail.customer.name" :src="detail.customer.avatar" :id="cid" :size="64" />
              <p class="mt-3 font-semibold">{{ detail.customer.name }}</p>
              <p class="text-sm muted">{{ detail.customer.company }}</p>
              <RouterLink :to="`/admin/customers/${cid}`" class="mt-2 inline-flex items-center gap-1 text-sm font-semibold text-wine-700 hover:underline dark:text-wine-200">Карточка клиента<Icon name="chevron" :size="14" /></RouterLink>
            </div>
            <div class="mt-4 grid grid-cols-2 gap-2">
              <div class="rounded-2xl bg-white p-3 text-center shadow-card dark:bg-night-card dark:shadow-none"><p class="text-[11px] muted">Заказов</p><p class="font-semibold tabular-nums">{{ detail.stats.orders }}</p></div>
              <div class="rounded-2xl bg-white p-3 text-center shadow-card dark:bg-night-card dark:shadow-none"><p class="text-[11px] muted">На сумму</p><p class="font-semibold tabular-nums">{{ money(detail.stats.spent) }}</p></div>
            </div>
            <template v-if="org">
              <p class="mb-2 mt-5 text-xs font-semibold uppercase tracking-wide muted">Люди ИП</p>
              <ul class="space-y-1.5 text-sm">
                <li v-for="m in org.members" :key="m.id" class="rounded-2xl bg-white p-2.5 shadow-card dark:bg-night-card dark:shadow-none">
                  <RouterLink :to="`/admin/chats/${m.customer_id}`" class="font-semibold hover:underline">{{ m.name }}</RouterLink>
                  <span class="text-xs muted"> · {{ m.role === 'owner' ? 'владелец' : m.all_points ? 'все адреса' : m.point_ids.map(pointTitle).join(', ') || 'без адресов' }}</span>
                </li>
              </ul>
              <p class="mt-2 text-[11px] muted">Людей приглашает и раздаёт им адреса владелец ИП в своём профиле.</p>
            </template>
            <p class="mb-2 mt-5 text-xs font-semibold uppercase tracking-wide muted">Заказы</p>
            <ul class="space-y-2">
              <li v-for="o in detail.orders" :key="o.id">
                <button type="button" class="w-full rounded-2xl bg-white p-3 text-left shadow-card transition hover:ring-2 hover:ring-wine-200 dark:bg-night-card dark:shadow-none dark:hover:ring-night-line" @click="org ? (thread = o.id) : (drawer = o.id)">
                  <span class="flex items-center justify-between gap-2">
                    <span class="font-semibold">№{{ o.number }}</span>
                    <span class="rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
                  </span>
                  <span class="mt-1 flex items-center justify-between text-xs muted">
                    <span>{{ dayMonth(o.created_at) }} · {{ o.items }} поз.</span>
                    <span class="font-semibold tabular-nums text-ink dark:text-wine-50">{{ money(o.total) }}</span>
                  </span>
                  <span v-if="o.messages" class="mt-1 inline-flex items-center gap-1 text-[11px] text-wine-700 dark:text-wine-200"><Icon name="chat" :size="12" />{{ o.messages }} в переписке</span>
                </button>
              </li>
            </ul>
          </template>
        </div>
      </aside>
    </div>

    <!-- Заказы клиента на узком экране -->
    <SlideOver :open="panel" :title="detail?.customer.name || 'Заказы'" subtitle="Заказы клиента" width="420px" @close="panel = false">
      <ul v-if="detail" class="nice-scroll h-full space-y-2 overflow-y-auto p-4">
        <li v-for="o in detail.orders" :key="o.id">
          <button type="button" class="w-full rounded-2xl bg-white p-3 text-left shadow-card dark:bg-night-card dark:shadow-none" @click="panel = false; drawer = o.id">
            <span class="flex items-center justify-between gap-2"><span class="font-semibold">№{{ o.number }}</span>
              <span class="rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span></span>
            <span class="mt-1 flex items-center justify-between text-xs muted"><span>{{ dayMonth(o.created_at) }} · {{ o.items }} поз.</span><span class="font-semibold tabular-nums text-ink dark:text-wine-50">{{ money(o.total) }}</span></span>
          </button>
        </li>
      </ul>
    </SlideOver>
    <OrderDrawer :order-id="drawer" @close="drawer = null" @changed="loadDetail(); loadList()" />
  </div>
</template>
