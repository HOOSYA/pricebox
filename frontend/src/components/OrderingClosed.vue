<script setup lang="ts">
import { nextOpenText, type OrderingState } from '@/composables/ordering'
import Icon from '@/components/Icon.vue'

defineProps<{ state: OrderingState }>()
</script>

<template>
  <div class="card flex gap-3 border border-amber-200 bg-amber-50/80 p-4 dark:border-amber-900/50 dark:bg-amber-900/20">
    <Icon name="clock" :size="22" class="mt-0.5 shrink-0 text-amber-700 dark:text-amber-300" />
    <div class="min-w-0 text-sm">
      <p class="font-semibold text-amber-900 dark:text-amber-100">Приём заказов сейчас закрыт</p>
      <p class="mt-0.5 text-amber-900/80 dark:text-amber-100/80">{{ state.message }}</p>
      <p v-if="state.next_open" class="mt-1 text-amber-900/80 dark:text-amber-100/80">{{ nextOpenText(state) }}. Корзина сохранится.</p>
    </div>
  </div>
</template>
