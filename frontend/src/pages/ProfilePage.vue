<script setup lang="ts">
import { defineComponent, h, reactive, ref, watch, watchEffect } from 'vue'
import { api } from '@/api/client'
import { ORDER_STATUS, type Order } from '@/api/types'
import { dateTime, money } from '@/api/format'
import { useRouter } from 'vue-router'
import { useAuth } from '@/stores/auth'
import { useTheme } from '@/composables/theme'
import Icon from '@/components/Icon.vue'
import AccessBanner from '@/components/AccessBanner.vue'
import AccountMethods from '@/components/auth/AccountMethods.vue'
import NotifySettings from '@/components/auth/NotifySettings.vue'
import AppCard from '@/components/auth/AppCard.vue'
import PointsManager from '@/components/PointsManager.vue'
import OrgCard from '@/components/OrgCard.vue'
import type { OrgInfo } from '@/api/types'
import InstallBanner from '@/components/InstallBanner.vue'
import { useLive } from '@/composables/live'

const auth = useAuth()
const router = useRouter()
const { mode } = useTheme()
const form = reactive({ name: '', phone: '', company: '' })
const busy = ref(false)
const msg = ref('')
const err = ref('')
watchEffect(() => {
  const c = auth.customer
  if (c) Object.assign(form, { name: c.name || '', phone: c.phone || '', company: c.company || '' })
})
const orders = ref<Order[]>([])
const ordersTotal = ref(0)
const PAGE = 30
const shown = ref(PAGE)
async function loadOrders() {
  if (!auth.customer) return
  try {
    const r = await api<{ items: Order[]; total: number }>('/orders', { query: { limit: Math.min(shown.value, 50) } })
    orders.value = r.items
    ordersTotal.value = r.total
  } catch { /* не критично */ }
}
async function moreOrders() {
  try {
    const r = await api<{ items: Order[]; total: number }>('/orders', { query: { limit: PAGE, offset: orders.value.length } })
    const have = new Set(orders.value.map((o) => o.id))
    orders.value = [...orders.value, ...r.items.filter((o) => !have.has(o.id))]
    ordersTotal.value = r.total
    shown.value = orders.value.length
  } catch { /* не критично */ }
}
// Загрузка при входе в аккаунт (а не по «список пуст»: у клиента без заказов это гоняло запросы по кругу)
watch(() => auth.customer?.id, (id) => { if (id) loadOrders() }, { immediate: true })
// Статусы заказов в списке обновляются в реальном времени
useLive('/me/events', false, (e) => { if (e.kind !== 'read') loadOrders() })

async function save() {
  busy.value = true; msg.value = ''; err.value = ''
  try { await auth.updateProfile({ ...form }); msg.value = 'Сохранено' } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
async function logout() { await auth.logout(); router.push('/') }
const switching = ref(false)
async function openAdmin() {
  switching.value = true; err.value = ''
  const { switchToAdmin } = await import('@/api/admin')
  if (await switchToAdmin()) router.push('/admin')
  else err.value = 'Нет доступа к управлению'
  switching.value = false
}
const ThemeCard = defineComponent({
  setup: () => () => h('div', { class: 'card mt-4 p-5' }, [
    h('p', { class: 'mb-3 text-sm font-semibold' }, 'Оформление'),
    h('div', { class: 'flex gap-1 rounded-2xl bg-wine-50 p-1 text-sm font-semibold dark:bg-night-line' },
      (['light', 'system', 'dark'] as const).map((m) => h('button', {
        key: m, type: 'button', onClick: () => { mode.value = m },
        class: ['h-10 flex-1 rounded-xl transition', mode.value === m ? 'bg-white text-wine-800 shadow-sm dark:bg-night-card dark:text-white' : 'muted'],
      }, m === 'light' ? 'Светлая' : m === 'dark' ? 'Тёмная' : 'Авто'))),
  ]),
})
// ИП: адреса организации — у владельца редактируемые, у человека на адресе — только просмотр
const orgCard = ref<InstanceType<typeof OrgCard> | null>(null)
const points = ref<InstanceType<typeof PointsManager> | null>(null)
const org = ref<OrgInfo | null>(null)
function onOrg(o: OrgInfo | null) { const was = org.value?.id; org.value = o; if (was !== o?.id) { points.value?.load(); loadOrders() } }
const orgPoint = (id?: number | null) => { const p = org.value?.points.find((x) => x.id === id); return p ? p.title || p.address : '' }
const ROLE: Record<string, string> = { developer: 'разработчик', owner: 'владелец', admin: 'старший менеджер', manager: 'менеджер', purchasing: 'закупка', storekeeper: 'кладовщик' }
</script>

<template>
  <main class="pt-safe pb-nav mx-auto px-4" :class="auth.customer ? 'max-w-md lg:max-w-6xl' : 'max-w-md'">
    <template v-if="auth.customer">
      <!-- Шапка профиля -->
      <header class="flex items-center gap-4 pt-8">
        <span class="grid h-14 w-14 shrink-0 place-items-center rounded-full bg-wine-700 font-serif text-2xl font-bold text-white lg:h-16 lg:w-16">
          {{ (auth.customer.name || auth.customer.email || '?').trim().charAt(0).toUpperCase() }}</span>
        <div class="min-w-0 flex-1">
          <h1 class="h-serif truncate text-3xl">{{ auth.customer.name || 'Профиль' }}</h1>
          <p class="truncate text-sm muted">{{ [auth.customer.email, auth.customer.phone, auth.customer.company].filter(Boolean).join(' · ') || 'Заполните контакты для заказов' }}</p>
          <p v-if="auth.customer.discount_pct" class="mt-1.5 inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300">
            {{ auth.customer.org ? 'Скидка организации' : 'Ваша скидка' }} {{ Number(auth.customer.discount_pct) }}% на все заказы</p>
        </div>
        <button class="btn-ghost hidden h-10 px-4 text-sm lg:inline-flex" @click="logout"><Icon name="logout" :size="18" />Выйти</button>
      </header>

      <div class="mt-6 lg:grid lg:grid-cols-[minmax(0,1fr)_400px] lg:items-start lg:gap-6">
        <!-- Левая колонка: доступ, управление, заказы -->
        <div class="space-y-4">
          <AccessBanner />
          <InstallBanner />
          <button v-if="auth.customer.staff_role" class="card flex w-full items-center gap-4 border border-wine-200 p-4 text-left transition hover:shadow-lift dark:border-wine-900"
            :disabled="switching" @click="openAdmin">
            <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-wine-700 text-white"><Icon name="settings" /></span>
            <span class="min-w-0 flex-1"><span class="block font-semibold">Управление магазином</span>
              <span class="block text-xs muted">Заказы, клиенты, прайс и каталог · вы {{ ROLE[auth.customer.staff_role] }}</span></span>
            <Icon name="chevron" class="muted" />
          </button>
          <section>
            <p class="mb-2 px-1 text-sm font-semibold">{{ org ? (org.me?.full ? 'Заказы организации' : 'Заказы моих адресов') : 'Мои заказы' }}</p>
            <ul v-if="orders.length" class="card divide-y divide-wine-50 dark:divide-night-line">
              <li v-for="o in orders" :key="o.id">
                <RouterLink :to="`/orders/${o.id}`" class="flex items-center gap-3 px-4 py-3 transition hover:bg-wine-50/50 dark:hover:bg-night-line/40 lg:px-5 lg:py-4">
                  <div class="min-w-0 flex-1">
                    <p class="text-sm font-semibold"><span v-if="o.kind === 'preorder'" class="mr-1 rounded-md bg-sky-100 px-1.5 py-0.5 text-[10px] font-bold uppercase text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">Предзаказ</span>№{{ o.number }} <span class="font-normal muted">· {{ dateTime(o.created_at) }}</span></p>
                    <p class="mt-0.5 text-xs muted">{{ o.positions }} поз. · {{ money(o.total) }}<template v-if="o.org_id && o.point_id"> · {{ orgPoint(o.point_id) }}</template><template v-if="o.org_id && o.mine === false"> · {{ o.contact?.name }}</template></p>
                    <p v-if="o.decisions" class="mt-1 text-xs font-semibold text-violet-700 dark:text-violet-300">Нужно ваше решение по замене</p>
                    <p v-if="o.unread" class="mt-1 text-xs font-semibold text-wine-700 dark:text-wine-300">💬 Новых сообщений: {{ o.unread }}</p>
                  </div>
                  <span class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
                  <Icon name="chevron" :size="18" class="shrink-0 muted" />
                </RouterLink>
              </li>
            </ul>
            <button v-if="orders.length && orders.length < ordersTotal" type="button" class="btn-ghost mt-2 h-10 w-full text-sm" @click="moreOrders">
              Показать ещё ({{ ordersTotal - orders.length }})
            </button>
            <div v-if="!orders.length" class="card p-5 text-center">
              <Icon name="bag" :size="32" class="mx-auto text-wine-300" />
              <p class="mt-2 text-sm muted">Заказов пока нет</p>
              <RouterLink to="/catalog" class="btn-primary mt-4 h-10 px-5 text-sm">Открыть каталог</RouterLink>
            </div>
          </section>
        </div>

        <!-- Правая колонка: контакты, способы входа, оформление -->
        <div class="mt-4 lg:mt-0">
          <form class="card space-y-3 p-5" @submit.prevent="save">
            <p class="text-sm font-semibold">Контактные данные для заказов</p>
            <input v-model="form.name" class="input" placeholder="Имя" autocomplete="name" />
            <input v-model="form.phone" class="input" type="tel" placeholder="+7 900 000-00-00" autocomplete="tel" />
            <input v-model="form.company" class="input" placeholder="Компания (необязательно)" autocomplete="organization" />
            <p v-if="err" class="text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>
            <p v-if="msg" class="text-sm text-emerald-700 dark:text-emerald-400">{{ msg }}</p>
            <button class="btn-primary w-full" :disabled="busy">Сохранить</button>
          </form>
          <OrgCard ref="orgCard" class="mt-4" @changed="onOrg" />
          <PointsManager ref="points" base="/me/points" class="mt-4" :readonly="!!org && !org.me?.owner"
            :title="org ? (org.me?.owner ? 'Адреса организации' : 'Мои адреса в организации') : 'Мои адреса'"
            :hint="org ? (org.me?.owner ? 'Магазины ИП. Их можно раздать людям в приглашении.' : 'Адреса назначает владелец ИП.') : undefined"
            @changed="org?.me?.owner && orgCard?.load()" />
          <AccountMethods />
          <AppCard />
          <NotifySettings />
          <ThemeCard />
          <button class="btn-ghost mt-4 w-full lg:hidden" @click="logout"><Icon name="logout" :size="18" />Выйти</button>
          <RouterLink to="/credits" class="mt-4 block text-center text-xs muted underline">Авторы фотографий</RouterLink>
        </div>
      </div>
    </template>

    <template v-else>
      <h1 class="h-serif pt-8 text-3xl">Профиль</h1>
      <div class="card mt-6 p-6 text-center">
        <Icon name="user" :size="40" class="mx-auto text-wine-300" />
        <p class="mt-3 text-sm muted">Войдите, чтобы оформлять заказы и видеть их историю</p>
        <RouterLink to="/login" class="btn-primary mt-5 w-full">Войти</RouterLink>
      </div>
      <div class="mt-4"><InstallBanner /></div>
      <ThemeCard />
      <RouterLink to="/credits" class="mt-6 block text-center text-xs muted underline">Авторы фотографий</RouterLink>
    </template>
  </main>
</template>
