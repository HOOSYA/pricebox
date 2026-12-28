<script setup lang="ts">
// Заказ во всплывающей панели — из чата и с доски, не уходя со страницы
import { computed, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { ApiError } from '@/api/client'
import { ITEM_STATUS, ORDER_STATUS, type Order, type OrderStatus } from '@/api/types'
import { dateTime, dayMonth, money } from '@/api/format'
import Icon from '@/components/Icon.vue'
import SlideOver from '@/components/SlideOver.vue'
import OrderOrgCard from '@/components/admin/OrderOrgCard.vue'
import type { AdminOrder } from '@/api/admin'

const props = defineProps<{ orderId: number | null }>()
const emit = defineEmits<{ close: []; changed: [] }>()
type Detail = Order & AdminOrder & { allowed: OrderStatus[]; manager: string | null; unread: number }
const o = ref<Detail | null>(null)
const error = ref('')
const busy = ref(false)
async function load() {
  if (!props.orderId) return
  error.value = ''
  try { o.value = await adminApi<Detail>(`/admin/orders/${props.orderId}`) } catch (e) { error.value = (e as Error).message }
}
watch(() => props.orderId, (v) => { o.value = null; if (v) load() }, { immediate: true })
async function setStatus(s: OrderStatus) {
  if (!o.value) return
  let force = false
  for (;;) {
    busy.value = true; error.value = ''
    try {
      await adminApi(`/admin/orders/${o.value.id}/status`, { method: 'POST', retry: true, body: { status: s, force } })
      await load(); emit('changed')
      return
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.data?.code === 'order_busy') {
        busy.value = false
        if (confirm(`${e.message}\n\nВсё равно перевести?`)) { force = true; continue }
        return
      }
      error.value = (e as Error).message
      return
    } finally { busy.value = false }
  }
}
const items = computed(() => o.value?.items ?? [])
</script>

<template>
  <SlideOver :open="!!orderId" width="520px" @close="emit('close')">
    <template #title>
      <div v-if="o" class="flex items-center gap-2">
        <p class="font-semibold">Заказ №{{ o.number }}</p>
        <span class="rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
      </div>
      <p v-else class="font-semibold">Заказ</p>
      <p v-if="o" class="truncate text-xs muted">{{ dateTime(o.created_at) }} · {{ o.contact.name }}<template v-if="o.contact.company"> · {{ o.contact.company }}</template></p>
    </template>
    <div class="nice-scroll h-full overflow-y-auto p-4 sm:p-5">
      <p v-if="error" class="card mb-3 p-4 text-sm text-red-700">{{ error }}</p>
      <div v-if="!o" class="space-y-3"><div v-for="n in 4" :key="n" class="h-16 animate-pulse rounded-2xl bg-wine-50 dark:bg-night-line" /></div>
      <template v-else>
        <div class="grid grid-cols-3 gap-2">
          <div class="card p-3"><p class="text-[11px] muted">Сумма</p><p class="mt-0.5 font-semibold tabular-nums">{{ money(o.total) }}</p></div>
          <div class="card p-3"><p class="text-[11px] muted">Позиций</p><p class="mt-0.5 font-semibold tabular-nums">{{ o.positions }}</p></div>
          <div class="card p-3"><p class="text-[11px] muted">Получение</p><p class="mt-0.5 truncate font-semibold">{{ o.desired_date ? dayMonth(o.desired_date) : '—' }}</p></div>
        </div>
        <p v-if="o.comment" class="card mt-2 p-3 text-sm italic muted">«{{ o.comment }}»</p>
        <OrderOrgCard v-if="o.org" class="mt-2" :order="o" @changed="(v) => { if (o?.org) o.org.chat_in_common = v; emit('changed') }" @navigate="emit('close')" />

        <section class="card mt-3 p-4">
          <p class="text-sm font-semibold">Состав</p>
          <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
            <li v-for="it in items" :key="it.id" class="flex items-center gap-3 py-2.5" :class="it.status === 'removed' ? 'opacity-50' : ''">
              <img v-if="it.image" :src="it.image" alt="" class="h-11 w-11 shrink-0 rounded-xl object-cover" />
              <span v-else class="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-400 dark:bg-night-line"><Icon name="flower" :size="18" /></span>
              <div class="min-w-0 flex-1">
                <p class="truncate text-sm font-medium" :class="it.status === 'removed' ? 'line-through' : ''">{{ it.title }}</p>
                <p class="text-xs tabular-nums muted">{{ it.qty }} уп. × {{ money(it.unit_price) }}</p>
                <span v-if="it.status && it.status !== 'ok'" class="mt-1 inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="ITEM_STATUS[it.status].cls">{{ ITEM_STATUS[it.status].label }}</span>
              </div>
              <p class="shrink-0 text-sm font-semibold tabular-nums">{{ money(it.line_total) }}</p>
            </li>
          </ul>
        </section>

        <section v-if="o.allowed?.length" class="card mt-3 p-4">
          <p class="text-sm font-semibold">Перевести в статус</p>
          <div class="mt-2 flex flex-wrap gap-2">
            <button v-for="s in o.allowed" :key="s" type="button" class="chip h-9" :disabled="busy" @click="setStatus(s)">{{ ORDER_STATUS[s].label }}</button>
          </div>
        </section>
        <RouterLink :to="`/admin/orders/${o.id}`" class="btn-primary mt-4 w-full" @click="emit('close')">Открыть заказ полностью<Icon name="chevron" :size="18" /></RouterLink>
      </template>
    </div>
  </SlideOver>
</template>
