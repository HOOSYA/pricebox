<script setup lang="ts">
// Чат с менеджером: вся переписка клиента с магазином в одном месте (сайт и Telegram).
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { lockScroll } from '@/composables/keyboard'
import { useRoute, useRouter } from 'vue-router'
import { api, tokens } from '@/api/client'
import type { ChatOrder, OrderStatus } from "@/api/types"
import { chatUnread } from '@/composables/chat'
import Icon from '@/components/Icon.vue'
import ChatThread from '@/components/ChatThread.vue'

const route = useRoute()
const router = useRouter()
const active = ref<ChatOrder[]>([])
const manager = ref<string | null>(null)
const authed = computed(() => !!tokens.customer)
const preset = computed(() => (route.query.order ? Number(route.query.order) : null))
lockScroll(true)
onUnmounted(() => lockScroll(false))
onMounted(async () => {
  if (!authed.value) return
  try {
    const r = await api<{ active: { id: number; number: number; status: OrderStatus }[]; manager: string | null }>('/me/chat', { query: { after: 2147483647 } })
    active.value = r.active.map(({ id, number, status }) => ({ id, number, status })); manager.value = r.manager
  } catch { /* нет сети */ }
})
const def = computed(() => preset.value ?? (active.value.length === 1 ? active.value[0].id : null))
</script>

<template>
  <main class="chat-screen pt-safe mx-auto flex max-w-3xl flex-col lg:px-4 lg:py-6">
    <div class="flex min-h-0 flex-1 flex-col overflow-hidden bg-cream dark:bg-night lg:card lg:h-[calc(100dvh-7rem)] lg:flex-none">
      <header class="flex shrink-0 items-center gap-3 border-b border-wine-100 bg-white/80 px-3 py-2.5 backdrop-blur dark:border-night-line dark:bg-night-card/80 sm:px-5">
        <button type="button" class="grid h-10 w-10 shrink-0 place-items-center rounded-full hover:bg-wine-50 dark:hover:bg-night-line lg:hidden" aria-label="Назад" @click="router.back()"><Icon name="back" /></button>
        <span class="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-wine-700 text-white"><Icon name="chat" :size="19" /></span>
        <div class="min-w-0 flex-1">
          <p class="truncate font-semibold">{{ manager ? `Менеджер ${manager}` : 'Чат с менеджером' }}</p>
          <p class="truncate text-xs muted">Ответим здесь и в Telegram</p>
        </div>
      </header>
      <div v-if="!authed" class="grid flex-1 place-items-center p-6 text-center">
        <div><p class="font-semibold">Войдите, чтобы написать менеджеру</p><RouterLink to="/login?next=/chat" class="btn-primary mt-4">Войти</RouterLink></div>
      </div>
      <ChatThread v-else class="min-h-0 flex-1" :orders="active" :default-order="def" @open-order="(id) => router.push(`/orders/${id}`)" @read="chatUnread = 0" />
    </div>
  </main>
</template>
