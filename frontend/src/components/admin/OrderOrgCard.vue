<script setup lang="ts">
// Заказ ИП в окне менеджера: организация, адрес, человек на адресе; ветка чата заказа и переключатель
// «показывать в общем чате ИП»; быстрый переход в общий чат организации.
import { ref } from 'vue'
import { adminApi, type AdminOrder } from '@/api/admin'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ order: AdminOrder }>()
const emit = defineEmits<{ changed: [inCommon: boolean]; navigate: [] }>()
const busy = ref(false)
const err = ref('')
async function toggle(on: boolean) {
  busy.value = true; err.value = ''
  try {
    await adminApi(`/admin/chats/orders/${props.order.id}/mode`, { method: 'PATCH', body: { in_common: on } })
    emit('changed', on)
  } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <section v-if="order.org" class="card p-4 text-sm">
    <p class="flex items-center gap-2 font-semibold"><span class="rounded bg-wine-100 px-1.5 text-[10px] font-bold text-wine-800 dark:bg-night-line dark:text-wine-100">ИП</span>{{ order.org.name }}</p>
    <dl class="mt-2 space-y-1">
      <div class="flex gap-2"><dt class="w-20 shrink-0 muted">Адрес</dt>
        <dd>{{ order.org.point ? [order.org.point.title, order.org.point.address].filter(Boolean).join(' · ') : 'не указан' }}</dd></div>
      <div v-if="order.org.person" class="flex gap-2"><dt class="w-20 shrink-0 muted">Оформил(а)</dt>
        <dd>{{ order.org.person.name || 'Без имени' }}<span v-if="order.org.person.phone" class="tabular-nums muted"> · {{ order.org.person.phone }}</span></dd></div>
    </dl>
    <label class="mt-3 flex min-h-[40px] cursor-pointer items-center gap-2">
      <input type="checkbox" class="h-5 w-5 accent-wine-700" :checked="order.org.chat_in_common" :disabled="busy"
        @change="toggle(($event.target as HTMLInputElement).checked)" />
      <span>Переписка заказа видна в общем чате ИП<span class="block text-xs muted">Выключено — у заказа своя ветка, её видят автор и те, кто отвечает за этот адрес</span></span>
    </label>
    <div class="mt-2 grid grid-cols-2 gap-2">
      <RouterLink :to="`/admin/chats/${order.org.owner_id}?thread=${order.id}`" class="btn-ghost h-10 text-xs" @click="emit('navigate')"><Icon name="chat" :size="15" />Ветка заказа</RouterLink>
      <RouterLink :to="`/admin/chats/${order.org.owner_id}?thread=0`" class="btn-ghost h-10 text-xs" @click="emit('navigate')"><Icon name="users" :size="15" />Общий чат ИП</RouterLink>
    </div>
    <p v-if="err" class="mt-2 text-xs text-red-600">{{ err }}</p>
  </section>
</template>
