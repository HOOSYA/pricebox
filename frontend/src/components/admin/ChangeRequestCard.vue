<script setup lang="ts">
// Запрос клиента на изменение заказа: «Клиент просит: …» — что было и что станет, применить или отклонить.
// Кладовщик уже начал сборку или заказ собран — применить нельзя, причина видна сразу.
import { computed, ref } from 'vue'
import { adminApi, type AdminOrder } from '@/api/admin'
import { dateTime, dayMonth, money } from '@/api/format'
import { deliveryPlace } from '@/composables/delivery'
import type { Delivery } from '@/api/types'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ order: AdminOrder }>()
const emit = defineEmits<{ update: [AdminOrder] }>()
const r = computed(() => props.order.change_request ?? null)
const comment = ref('')
const busy = ref(false)
const error = ref('')

const dlvText = (d: Delivery | null | undefined) => (d ? [d.type_label, deliveryPlace(d)].filter(Boolean).join(' · ') : 'не указана')
const day = (s: string | null | undefined) => (s ? dayMonth(s) : 'без даты')

async function decide(apply: boolean) {
  if (!r.value) return
  if (!apply && !confirm('Отклонить запрос клиента? Заказ останется как есть.')) return
  busy.value = true; error.value = ''
  try {
    emit('update', await adminApi<AdminOrder>(`/admin/orders/${props.order.id}/change-requests/${r.value.id}/${apply ? 'apply' : 'reject'}`,
      { method: 'POST', body: { comment: comment.value.trim() || null }, retry: true }))
    comment.value = ''
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <section v-if="r && r.status === 'pending'" class="card border-2 border-amber-400 bg-amber-50/90 p-4 sm:p-5 dark:border-amber-700 dark:bg-amber-900/25">
    <p class="flex items-center gap-2 font-semibold text-amber-950 dark:text-amber-50"><Icon name="alert" :size="18" class="shrink-0" />Клиент просит изменить заказ</p>
    <p class="mt-0.5 text-xs text-amber-900/80 dark:text-amber-100/80">{{ r.by || 'Клиент' }} · {{ dateTime(r.created_at) }}</p>

    <p v-if="r.cancel" class="mt-3 rounded-2xl bg-white/70 p-3 text-sm font-semibold text-red-700 dark:bg-night-card dark:text-red-300">Отменить заказ</p>
    <ul v-if="r.items" class="mt-3 space-y-1.5 rounded-2xl bg-white/70 p-3 text-sm dark:bg-night-card">
      <li v-for="a in r.items.add" :key="'a' + a.product_id" class="flex gap-2">
        <span class="w-5 shrink-0 font-bold text-emerald-700 dark:text-emerald-400">+</span>
        <span class="min-w-0 flex-1 break-words">{{ a.title }} × {{ a.qty }}</span>
        <span class="shrink-0 tabular-nums muted">≈ {{ money(a.unit_price * a.qty) }}</span>
      </li>
      <li v-for="c in r.items.changes" :key="'c' + c.id" class="flex gap-2">
        <span class="w-5 shrink-0 font-bold" :class="c.to === 0 ? 'text-red-700 dark:text-red-300' : 'text-amber-800 dark:text-amber-200'">{{ c.to === 0 ? '−' : '~' }}</span>
        <span class="min-w-0 flex-1 break-words" :class="c.to === 0 ? 'line-through' : ''">{{ c.title }}</span>
        <span class="shrink-0 tabular-nums">{{ c.to === 0 ? 'убрать' : `${c.from} → ${c.to}` }}</span>
      </li>
    </ul>
    <ul v-if="r.delivery" class="mt-3 space-y-1.5 rounded-2xl bg-white/70 p-3 text-sm dark:bg-night-card">
      <li v-if="r.delivery.date" class="break-words"><span class="muted">Дата:</span> {{ day(r.delivery.date.from) }} → <b>{{ day(r.delivery.date.to) }}</b></li>
      <li v-if="r.delivery.delivery" class="break-words"><span class="muted">Доставка:</span> {{ dlvText(r.delivery.delivery.from) }} → <b>{{ dlvText(r.delivery.delivery.to) }}</b></li>
    </ul>

    <p v-if="r.block_reason" class="mt-3 flex items-start gap-2 rounded-2xl bg-red-50 p-3 text-sm font-medium text-red-800 dark:bg-red-900/30 dark:text-red-200">
      <Icon name="box" :size="16" class="mt-0.5 shrink-0" />{{ r.block_reason }}</p>
    <p v-else-if="r.items?.add.length" class="mt-2 text-xs text-amber-900/80 dark:text-amber-100/80">Цены новых позиций пересчитаются по текущему прайсу при применении.</p>

    <input v-model="comment" class="input mt-3 h-11 text-sm" maxlength="1000" placeholder="Комментарий клиенту (необязательно)" aria-label="Комментарий клиенту" />
    <div class="mt-2 grid grid-cols-2 gap-2">
      <button class="btn-primary h-11 text-sm" :disabled="busy || !r.can_apply" @click="decide(true)"><Icon name="check" :size="16" />Применить</button>
      <button class="btn-ghost h-11 text-sm" :disabled="busy" @click="decide(false)">Отклонить</button>
    </div>
    <p v-if="error" class="mt-2 text-sm text-red-700 dark:text-red-300">{{ error }}</p>
  </section>
</template>
