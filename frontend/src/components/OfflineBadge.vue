<script setup lang="ts">
// Маленькая плашка «Нет сети» сверху по центру — заметно, но не мешает. Исчезает сама, когда связь вернулась.
import { netDown } from '@/composables/network'
import Icon from './Icon.vue'
</script>

<template>
  <Transition enter-from-class="-translate-y-3 opacity-0" leave-to-class="-translate-y-3 opacity-0">
    <div v-if="netDown" class="pointer-events-none fixed inset-x-0 z-[60] flex justify-center transition duration-200"
      :style="{ top: 'calc(var(--safe-top) + 6px)' }" role="status" aria-live="polite">
      <span class="inline-flex items-center gap-1.5 rounded-full bg-stone-900/85 px-3 py-1 text-[12px] font-semibold text-white shadow-lift backdrop-blur dark:bg-stone-100/90 dark:text-stone-900">
        <Icon name="wifi-off" :size="14" />Нет сети
      </span>
    </div>
  </Transition>
</template>
