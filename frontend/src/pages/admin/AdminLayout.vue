<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { api, ApiError, tokens } from '@/api/client'
import { useTheme } from '@/composables/theme'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'
import BrandLogo from '@/components/BrandLogo.vue'
import { useInfo } from '@/stores/info'
import { useLive } from '@/composables/live'
import { restorePhotoJobs } from '@/composables/photoQueue'

const info = useInfo()

const router = useRouter()
const route = useRoute()
const { isDark, toggle } = useTheme()
const me = ref<{ name: string; email: string; role: string; role_label: string; account: string | null; perms: string[] } | null>(null)
const NAV = [
  { to: '/admin', label: 'Панель', icon: 'home', exact: true },
  { to: '/admin/orders', label: 'Заказы', icon: 'list', badge: true, perm: ['orders'] },
  { to: '/admin/chats', label: 'Чаты', icon: 'chat', chats: true, perm: ['orders'] },
  { to: '/admin/customers', label: 'Клиенты', icon: 'users', perm: ['orders'], pending: true },
  { to: '/admin/warehouse', label: 'Склад', icon: 'box', perm: ['warehouse'] },
  { to: '/admin/supply', label: 'Закупка', icon: 'truck', perm: ['supply', 'items'], module: 'supply' },
  { to: '/admin/preorder', label: 'Предзаказ', icon: 'calendar', perm: ['preorder'], module: 'preorder' },
  { to: '/admin/mailing', label: 'Рассылка', icon: 'mail', perm: ['mailing'], module: 'mailing' },
  { to: '/admin/catalog', label: 'Каталог', icon: 'grid' },
  { to: '/admin/prices', label: 'Актуальный прайс', icon: 'box' },
  { to: '/admin/users', label: 'Пользователи', icon: 'user', perm: ['dev'] },
  { to: '/admin/settings', label: 'Настройки', icon: 'settings' },
]
// Пункты меню — по правам роли (настраиваются разработчиком в «Настройки → Права»)
const can = (p: string) => !!me.value?.perms?.includes(p)
const isSales = computed(() => can('orders'))
// Кладовщик (только склад): без панели со суммами, каталога и прайса
const isKeeper = computed(() => can('warehouse') && !can('orders') && !can('catalog'))
const KEEPER_HIDE = new Set(['/admin', '/admin/catalog', '/admin/prices'])
const nav = computed(() => NAV.filter((n) => (!n.perm || n.perm.some(can)) && (!('module' in n) || info.has(n.module as string))
  && !(isKeeper.value && KEEPER_HIDE.has(n.to))))
// Телефон: снизу 4 главных раздела + «Меню» (все разделы плитками, тема, магазин, выход)
const tabs = computed(() => nav.value.slice(0, 4))
const rest = computed(() => nav.value.slice(tabs.value.length))
const more = ref(false)
const restActive = computed(() => rest.value.some((n) => router.currentRoute.value.path.startsWith(n.to)))
const badgeOf = (n: (typeof NAV)[number]) => (n.badge ? newOrders.value : n.chats ? chats.value : n.pending ? pending.value : 0)
const isOn = (n: (typeof NAV)[number]) => { const p = router.currentRoute.value.path; return n.exact ? p === n.to : p.startsWith(n.to) }
const menuBadges = computed(() => rest.value.reduce((a, n) => a + badgeOf(n), 0))
const newOrders = ref(0)
const chats = ref(0)
/** Регистрации, ждущие одобрения (для тех, кто может одобрять) */
const pending = ref(0)
let timer: number | undefined
let polledAt = 0
// Счётчик новых заказов в меню обновляется раз в минуту
async function poll() {
  polledAt = Date.now()
  if (!me.value && !(await loadMe())) return
  if (can('approve') && can('orders')) adminApi<{ pending?: number }>('/admin/customers', { query: { limit: 1 } }).then((r) => (pending.value = r.pending ?? 0)).catch(() => {})
  if (!isSales.value) return
  try { newOrders.value = (await adminApi<{ counts: Record<string, number> }>('/admin/orders', { query: { limit: 1 } })).counts.new ?? 0 } catch { /* офлайн */ }
  adminApi<{ unread: number }>('/admin/chats/unread').then((r) => (chats.value = r.unread)).catch(() => {})
}
/** Кто вошёл. Нет связи — не выкидываем на вход (раньше любой сбой сети при открытии стирал сессию):
 *  меню без прав-зависимых пунктов, повторим при следующей проверке. Выкидываем только при отказе сервера. */
async function loadMe(): Promise<boolean> {
  try {
    me.value = await adminApi('/admin/auth/account')
    if (isKeeper.value && route.path === '/admin') router.replace('/admin/warehouse')
    return true
  } catch (e) {
    if (e instanceof ApiError && (e.status === 401 || e.status === 403)) { tokens.staff = null; router.replace({ path: '/admin/login', query: { next: route.fullPath } }) }
    return false
  }
}
onMounted(async () => {
  poll()
  timer = window.setInterval(poll, 60_000)
  restorePhotoJobs()  // фото, не дошедшие до сервера в прошлый раз, уходят снова
})
// Хуки роутера живут дольше страницы — снимаем их при выходе из управления (иначе с каждым входом
// их становилось больше, и каждый переход дёргал счётчики по нескольку раз)
const offNav = router.afterEach(() => {
  more.value = false
  if (tokens.staff && Date.now() - polledAt > 10_000) poll()  // при переходах — не чаще раза в 10 с
})
onUnmounted(() => { clearInterval(timer); clearTimeout(lt); offNav() })
// Новое сообщение клиента — счётчик «Чаты» сразу
let lt: number | undefined
useLive('/admin/events', true, (e) => { if (e.kind === 'message' || e.kind === 'read' || e.kind === 'reconnect') { clearTimeout(lt); lt = window.setTimeout(() => { if (isSales.value) adminApi<{ unread: number }>('/admin/chats/unread').then((r) => (chats.value = r.unread)).catch(() => {}) }, 400) } })
// «В магазин» — обычный интерфейс покупателя; вход в управление сохраняется, вернуться можно кнопкой «Управление»
const toShop = () => router.push('/')
// «Выйти из управления» — закрывает только сессию управления; на сайте вы остаётесь в своём аккаунте
function logout() { api('/auth/logout', { method: 'POST', staff: true }).finally(() => { tokens.staff = null; router.replace('/') }) }
</script>

<template>
  <div class="min-h-[100dvh] lg:flex">
    <aside class="sticky top-0 z-30 border-b border-wine-100 bg-white/85 backdrop-blur-xl dark:border-night-line dark:bg-night-card/85 lg:h-[100dvh] lg:w-64 lg:shrink-0 lg:border-b-0 lg:border-r">
      <div class="flex h-full flex-col">
        <div class="flex items-center gap-3 px-4 py-3 lg:px-5 lg:py-6" :style="{ paddingTop: 'max(12px, var(--safe-top))' }">
          <BrandLogo :size="36" />
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm font-semibold">Управление</p>
            <p class="truncate text-xs muted">{{ info.info?.brand?.short }}<template v-if="me"> · {{ me.role_label }}</template></p>
          </div>
          <button class="grid h-9 w-9 shrink-0 place-items-center rounded-full hover:bg-wine-50 dark:hover:bg-night-line" :aria-label="isDark ? 'Светлая тема' : 'Тёмная тема'" @click="toggle">
            <Icon :name="isDark ? 'sun' : 'moon'" :size="18" />
          </button>
          <!-- в магазин — значком (подпись есть в меню «Меню»), место в шапке не занимает -->
          <button class="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-wine-700 text-white lg:hidden" aria-label="В магазин" title="В магазин" @click="toShop">
            <Icon name="store" :size="17" />
          </button>
        </div>
        <nav class="hidden flex-col gap-1 px-3 lg:flex">
          <RouterLink v-for="n in nav" :key="n.to" :to="n.to" class="flex shrink-0 items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium muted transition hover:bg-wine-50 dark:hover:bg-night-line lg:gap-3 lg:py-2.5"
            :active-class="n.exact ? '' : '!bg-wine-700 !text-white'" :exact-active-class="'!bg-wine-700 !text-white'">
            <Icon :name="n.icon" :size="18" class="shrink-0" />{{ n.label }}
            <span v-if="n.badge && newOrders" class="rounded-full bg-wine-600 px-2 py-0.5 text-[11px] font-bold text-white lg:ml-auto">{{ newOrders }}</span>
            <span v-if="n.pending && pending" class="rounded-full bg-amber-500 px-2 py-0.5 text-[11px] font-bold text-white lg:ml-auto" title="Ждут одобрения">{{ pending }}</span>
            <span v-if="n.chats && chats" class="rounded-full bg-wine-600 px-2 py-0.5 text-[11px] font-bold text-white lg:ml-auto" title="Непрочитанные диалоги">{{ chats }}</span>
          </RouterLink>
        </nav>
        <div class="mt-auto hidden space-y-1 p-3 lg:block">
          <button class="btn-primary h-11 w-full text-sm" @click="toShop"><Icon name="store" :size="18" />Вернуться в магазин</button>
          <button class="flex w-full items-center justify-center gap-2 rounded-xl px-3 py-2 text-sm muted hover:bg-wine-50 dark:hover:bg-night-line" @click="logout"><Icon name="logout" :size="16" />Выйти из управления</button>
        </div>
      </div>
    </aside>
    <main class="min-w-0 flex-1 overflow-x-clip px-4 pt-4 sm:px-8 sm:py-6 lg:pb-6" :style="{ paddingBottom: route.meta.pick ? '0' : 'calc(72px + var(--safe-bottom))' }"><RouterView /></main>

    <!-- Нижнее меню на телефоне -->
    <nav v-if="!route.meta.pick" class="hide-on-kb stick-bottom fixed inset-x-0 bottom-0 z-40 border-t border-wine-100/70 bg-white/90 backdrop-blur-xl dark:border-night-line dark:bg-night-card/90 lg:hidden"
      :style="{ paddingBottom: 'var(--safe-bottom)' }" aria-label="Разделы управления">
      <ul class="flex h-16 items-stretch">
        <li v-for="n in tabs" :key="n.to" class="min-w-0 flex-1">
          <RouterLink :to="n.to" class="flex h-full flex-col items-center justify-center gap-0.5 text-[11px] font-medium muted"
            :active-class="n.exact ? '' : '!text-wine-700 dark:!text-wine-200'" exact-active-class="!text-wine-700 dark:!text-wine-200">
            <span class="relative"><Icon :name="n.icon" :size="23" />
              <span v-if="(n.badge && newOrders) || (n.pending && pending) || (n.chats && chats)" class="absolute -right-2.5 -top-1.5 min-w-[18px] rounded-full px-1 text-center text-[10px] font-bold leading-[18px] text-white"
                :class="n.pending ? 'bg-amber-500' : 'bg-wine-600'">{{ n.badge ? newOrders : n.chats ? chats : pending }}</span>
            </span>
            <span class="max-w-full truncate px-1">{{ n.label === 'Актуальный прайс' ? 'Прайс' : n.label }}</span>
          </RouterLink>
        </li>
        <li v-if="rest.length" class="min-w-0 flex-1">
          <button class="flex h-full w-full flex-col items-center justify-center gap-0.5 text-[11px] font-medium muted" :class="{ '!text-wine-700 dark:!text-wine-200': restActive || more }"
            aria-label="Меню" @click="more = true">
            <span class="relative"><Icon name="menu" :size="23" />
              <span v-if="menuBadges" class="absolute -right-1.5 -top-1 h-2.5 w-2.5 rounded-full bg-wine-600 ring-2 ring-white dark:ring-night-card" />
            </span>Меню
          </button>
        </li>
      </ul>
    </nav>
    <BottomSheet :open="more" title="Меню" @close="more = false">
      <div class="pb-2">
        <div v-if="me" class="mb-4 flex items-center gap-3 rounded-3xl bg-white p-3 shadow-card dark:bg-night">
          <span class="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-wine-700 font-serif text-lg font-bold text-white">{{ (me.name || me.email || '?').trim().charAt(0).toUpperCase() }}</span>
          <div class="min-w-0 flex-1">
            <p class="truncate font-semibold">{{ me.name || me.email }}</p>
            <p class="truncate text-xs muted">{{ me.role_label }}<template v-if="info.info?.brand?.short"> · {{ info.info.brand.short }}</template></p>
          </div>
          <button class="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100"
            :aria-label="isDark ? 'Светлая тема' : 'Тёмная тема'" @click="toggle"><Icon :name="isDark ? 'sun' : 'moon'" :size="19" /></button>
        </div>
        <div class="grid grid-cols-3 gap-2">
          <RouterLink v-for="n in nav" :key="n.to" :to="n.to"
            class="relative flex min-h-[84px] flex-col items-center justify-center gap-1.5 rounded-2xl bg-white px-1 py-3 text-center text-[12px] font-semibold leading-tight shadow-card transition active:scale-[.97] dark:bg-night"
            :class="isOn(n) ? '!bg-wine-700 !text-white' : 'text-ink dark:text-wine-50'">
            <Icon :name="n.icon" :size="22" :class="isOn(n) ? '' : 'text-wine-700 dark:text-wine-200'" />
            <span class="line-clamp-2">{{ n.label === 'Актуальный прайс' ? 'Прайс' : n.label }}</span>
            <span v-if="badgeOf(n)" class="absolute right-2 top-2 min-w-[18px] rounded-full px-1 text-center text-[10px] font-bold leading-[18px] text-white"
              :class="n.pending ? 'bg-amber-500' : 'bg-wine-600'">{{ badgeOf(n) }}</span>
          </RouterLink>
        </div>
        <div class="mt-4 grid grid-cols-2 gap-2">
          <button class="btn-primary h-12 text-sm" @click="more = false; toShop()"><Icon name="store" :size="18" />В магазин</button>
          <button class="btn-ghost h-12 text-sm" @click="logout"><Icon name="logout" :size="18" />Выйти</button>
        </div>
        <RouterLink to="/net" class="mt-3 flex items-center justify-center gap-1.5 text-xs font-medium text-wine-700 dark:text-wine-200" @click="more = false"><Icon name="wifi-off" :size="14" />Плохо грузится? Проверить связь</RouterLink>
      </div>
    </BottomSheet>
  </div>
</template>
