<script setup lang="ts">
import { chatUnread } from '@/composables/chat'
// Шапка для компьютера (lg+): навигация, корзина, профиль и вход в управление магазином для сотрудников.
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { tokens } from '@/api/client'
import { useAuth } from '@/stores/auth'
import { useCart, usePreCart } from '@/stores/cart'
import { usePreorder } from '@/composables/preorder'
import { useInfo } from '@/stores/info'
import { useTheme } from '@/composables/theme'
import Icon from './Icon.vue'
import BrandLogo from './BrandLogo.vue'

const auth = useAuth()
const cart = useCart()
const preCart = usePreCart()
const { preorder } = usePreorder()
const info = useInfo()
const router = useRouter()
const busy = ref(false)
const { isDark, toggle } = useTheme()
const isStaff = computed(() => !!auth.customer?.staff_role || !!tokens.staff)
const links = computed(() => [
  { to: '/', label: 'Главная', exact: true },
  { to: '/catalog', label: 'Каталог' },
  ...(preorder.value.open ? [{ to: '/preorder', label: 'Предзаказ' }] : []),
])
async function manage() {
  busy.value = true
  try { await router.push('/admin') } finally { busy.value = false }
}
</script>

<template>
  <header class="sticky top-0 z-40 hidden h-16 border-b border-wine-100/70 bg-cream/90 backdrop-blur-xl dark:border-night-line dark:bg-night/90 lg:block">
    <div class="mx-auto flex h-full max-w-7xl items-center gap-8 px-4">
      <RouterLink to="/" class="flex min-w-0 items-center gap-2.5">
        <BrandLogo :size="36" />
        <span class="min-w-0 leading-tight">
          <span class="block truncate font-serif text-lg font-bold text-wine-800 dark:text-wine-50">{{ info.info?.title || 'Актуальный прайс' }}</span>
          <span class="block truncate text-xs muted">{{ info.info?.brand?.short }}</span>
        </span>
      </RouterLink>
      <nav class="flex items-center gap-1" aria-label="Разделы">
        <RouterLink v-for="l in links" :key="l.to" :to="l.to" class="rounded-xl px-3.5 py-2 text-sm font-medium text-ink-soft transition hover:bg-wine-50 hover:text-wine-800 dark:text-wine-200/70 dark:hover:bg-night-line"
          :active-class="l.exact ? '' : '!bg-wine-50 !text-wine-800 dark:!bg-night-line dark:!text-wine-50'"
          :exact-active-class="'!bg-wine-50 !text-wine-800 dark:!bg-night-line dark:!text-wine-50'">{{ l.label }}</RouterLink>
      </nav>
      <div class="ml-auto flex items-center gap-2">
        <button v-if="isStaff" class="inline-flex h-10 items-center gap-2 rounded-xl border border-wine-200 px-3.5 text-sm font-semibold text-wine-800 transition hover:bg-wine-50 dark:border-wine-900 dark:text-wine-100 dark:hover:bg-night-line"
          :disabled="busy" @click="manage"><Icon name="settings" :size="18" />Управление</button>
        <RouterLink to="/cart" class="relative inline-flex h-10 items-center gap-2 rounded-xl bg-wine-700 px-4 text-sm font-semibold text-white transition hover:bg-wine-800 dark:bg-wine-600">
          <Icon name="bag" :size="18" />Заказ
          <span v-if="cart.positions + preCart.positions" class="grid h-5 min-w-5 place-items-center rounded-full bg-white px-1 text-[11px] font-bold text-wine-800">{{ cart.positions + preCart.positions }}</span>
        </RouterLink>
        <RouterLink v-if="auth.customer && !isStaff" to="/chat" class="relative grid h-10 w-10 place-items-center rounded-xl text-wine-800 transition hover:bg-wine-50 dark:text-wine-100 dark:hover:bg-night-line"
          title="Чат с менеджером" aria-label="Чат с менеджером" active-class="!bg-wine-50 dark:!bg-night-line"><Icon name="chat" :size="20" />
          <span v-if="chatUnread" class="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-wine-700 px-1 text-[11px] font-bold text-white">{{ chatUnread }}</span></RouterLink>
        <button class="grid h-10 w-10 place-items-center rounded-xl text-wine-800 transition hover:bg-wine-50 dark:text-wine-100 dark:hover:bg-night-line"
          :aria-label="isDark ? 'Светлая тема' : 'Тёмная тема'" @click="toggle"><Icon :name="isDark ? 'sun' : 'moon'" :size="20" /></button>
        <RouterLink to="/profile" class="grid h-10 w-10 place-items-center rounded-xl text-wine-800 transition hover:bg-wine-50 dark:text-wine-100 dark:hover:bg-night-line"
          :title="auth.customer ? (auth.customer.name || 'Профиль') : 'Войти'" aria-label="Профиль"><Icon name="user" :size="20" /></RouterLink>
      </div>
    </div>
  </header>
</template>
