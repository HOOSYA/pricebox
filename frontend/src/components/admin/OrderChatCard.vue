<script setup lang="ts">
// Карточка заказа: отрывок переписки по этому заказу + «Открыть чат» — весь диалог с клиентом
// во всплывающем окне, сообщения этого заказа выделены, новое сообщение по умолчанию — про этот заказ.
import { computed, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import type { ChatMessage, ChatOrder, OrderStatus } from '@/api/types'
import Icon from '@/components/Icon.vue'
import ChatThread from '@/components/ChatThread.vue'
import SlideOver from '@/components/SlideOver.vue'
import OrderDrawer from '@/components/admin/OrderDrawer.vue'

const props = defineProps<{ orderId: number; number: number; status: OrderStatus; customerId: number; customerName?: string; tick?: number; unread?: number
  /** Заказ ИП: у него своя ветка чата — открываем её, а не весь диалог */
  orgId?: number | null; orgOwnerId?: number | null }>()
const emit = defineEmits<{ read: [] }>()
const items = ref<ChatMessage[]>([])
const open = ref(false)
const orders = ref<ChatOrder[]>([])
const drawer = ref<number | null>(null)
async function load() {
  try { items.value = (await adminApi<{ items: ChatMessage[] }>(`/admin/orders/${props.orderId}/messages`)).items } catch { /* нет доступа */ }
}
async function loadOrders() {
  try {
    const d = await adminApi<{ orders: (ChatOrder & { status: OrderStatus })[] }>(`/admin/chats/${props.customerId}`)
    const act = d.orders.filter((o) => !['done', 'cancelled'].includes(o.status) || o.id === props.orderId)
    orders.value = act.map(({ id, number, status }) => ({ id, number, status }))
  } catch { orders.value = [{ id: props.orderId, number: props.number, status: props.status }] }
}
watch(() => [props.orderId, props.tick], load, { immediate: true })
const human = computed(() => items.value.filter((m) => m.author !== 'system'))
const last = computed(() => items.value.slice(-3))
const TIME = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
function show() { open.value = true; loadOrders() }
function close() { open.value = false; load(); emit('read') }
defineExpose({ open: show })
</script>

<template>
  <section class="card p-5">
    <div class="flex items-center justify-between gap-2">
      <p class="flex items-center gap-2 text-sm font-semibold"><Icon name="chat" :size="16" />Переписка по заказу
        <span v-if="human.length" class="font-normal muted">· {{ human.length }}</span></p>
      <span v-if="unread" class="rounded-full bg-wine-700 px-2 py-0.5 text-[11px] font-bold text-white">{{ unread }} новых</span>
    </div>
    <ul v-if="last.length" class="mt-3 space-y-2">
      <li v-for="m in last" :key="m.id" class="text-sm">
        <p v-if="m.author === 'system'" class="rounded-xl bg-wine-50/80 px-3 py-1.5 text-xs muted dark:bg-night-line">{{ m.text }}</p>
        <div v-else class="rounded-2xl px-3 py-2" :class="m.author === 'staff' ? 'ml-6 bg-wine-50 dark:bg-night-line' : 'mr-6 bg-white ring-1 ring-wine-100 dark:bg-night-card dark:ring-night-line'">
          <p class="flex justify-between gap-2 text-[11px] font-semibold muted"><span>{{ m.author === 'staff' ? (m.by || 'Менеджер') : (m.who || customerName || 'Клиент') }}</span><span class="font-normal">{{ TIME.format(new Date(m.at)) }}</span></p>
          <p class="line-clamp-2 break-words">{{ m.text || 'Фото' }}</p>
        </div>
      </li>
    </ul>
    <p v-else class="mt-2 text-sm muted">По этому заказу пока не переписывались.</p>
    <button type="button" class="btn-primary mt-4 h-11 w-full text-sm" @click="show"><Icon name="chat" :size="18" />Открыть чат с клиентом</button>
    <RouterLink :to="orgId ? `/admin/chats/${orgOwnerId || customerId}?thread=${orderId}` : `/admin/chats/${customerId}`" class="mt-2 flex items-center justify-center gap-1 text-xs font-medium muted hover:text-wine-700">В разделе «Чаты»<Icon name="chevron" :size="12" /></RouterLink>

    <SlideOver :open="open" width="600px" @close="close">
      <template #title>
        <p class="truncate font-semibold">{{ customerName || 'Клиент' }}</p>
        <p class="truncate text-xs muted">{{ orgId ? `Ветка заказа №${number} в чатах ИП` : `Весь диалог · сообщения по заказу №${number} выделены` }}</p>
      </template>
      <ChatThread v-if="open" staff :customer-id="customerId" :orders="orders" :focus-order="orgId ? null : orderId" :thread="orgId ? orderId : undefined" :org-id="orgId"
        @open-order="(id) => (drawer = id === orderId ? null : id)" />
    </SlideOver>
    <OrderDrawer :order-id="drawer" @close="drawer = null" />
  </section>
</template>
