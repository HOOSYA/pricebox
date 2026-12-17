<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import { chatUnread, refreshChatUnread } from '@/composables/chat'
import { tokens } from '@/api/client'
import { useAuth } from '@/stores/auth'
import { useCart, usePreCart } from '@/stores/cart'
import Icon from './Icon.vue'

const cart = useCart()
const preCart = usePreCart()
const auth = useAuth()
const base = [
  { to: '/', icon: 'home', label: 'Главная' },
  { to: '/catalog', icon: 'grid', label: 'Каталог' },
  { to: '/cart', icon: 'bag', label: 'Заказ' },
  { to: '/chat', icon: 'chat', label: 'Чат' },
  { to: '/profile', icon: 'user', label: 'Профиль' },
]
// Сотрудникам — пятая вкладка «Управление» (вход без пароля через привязанный аккаунт)
const staff = computed(() => !!(auth.customer?.staff_role || tokens.staff))
// Чат — клиентам; сотрудникам вместо него «Управление» (там раздел «Чаты» со всеми клиентами)
const items = computed(() => staff.value ? [...base.filter((i) => i.to !== '/chat'), { to: '/admin', icon: 'settings', label: 'Управление' }]
  : auth.customer ? base : base.filter((i) => i.to !== '/chat'))
const route = useRoute()
onMounted(() => refreshChatUnread(true))
watch(() => route.path, () => refreshChatUnread())
</script>

<template>
  <nav class="hide-on-kb fixed inset-x-0 bottom-0 z-40 transform-gpu lg:hidden border-t border-wine-100/70 bg-cream/90 backdrop-blur-xl dark:border-night-line dark:bg-night/90"
    :style="{ paddingBottom: 'var(--safe-bottom)' }" aria-label="Основная навигация">
    <ul class="mx-auto flex h-[var(--nav-h)] max-w-xl items-stretch">
      <li v-for="i in items" :key="i.to" class="flex-1">
        <RouterLink :to="i.to" class="group relative flex h-full flex-col items-center justify-center gap-0.5 text-[11px] font-medium text-ink-soft transition dark:text-wine-200/60"
          active-class="!text-wine-700 dark:!text-wine-200" :exact-active-class="i.to === '/' ? '!text-wine-700 dark:!text-wine-200' : ''">
          <span class="relative">
            <Icon :name="i.icon" :size="24" />
            <span v-if="i.to === '/chat' && chatUnread" class="absolute -right-2.5 -top-1.5 min-w-[18px] rounded-full bg-wine-700 px-1 text-center text-[10px] font-bold leading-[18px] text-white dark:bg-wine-500">{{ chatUnread }}</span>
            <span v-if="i.to === '/cart' && cart.positions + preCart.positions" class="absolute -right-2.5 -top-1.5 min-w-[18px] rounded-full bg-wine-700 px-1 text-center text-[10px] font-bold leading-[18px] text-white dark:bg-wine-500">
              {{ cart.positions + preCart.positions }}
            </span>
          </span>
          {{ i.label }}
        </RouterLink>
      </li>
    </ul>
  </nav>
</template>
