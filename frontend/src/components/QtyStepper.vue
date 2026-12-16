<script setup lang="ts">
import { ref, watch } from 'vue'
import { haptic } from '@/composables/telegram'
import Icon from './Icon.vue'

const props = defineProps<{ modelValue: number; size?: 'sm' | 'md'; min?: number }>()
const emit = defineEmits<{ 'update:modelValue': [number] }>()
const draft = ref(String(props.modelValue))
watch(() => props.modelValue, (v) => (draft.value = String(v)))

function set(v: number) { haptic(); emit('update:modelValue', Math.max(props.min ?? 0, Math.min(999, v))) }
function commit() {
  const n = parseInt(draft.value, 10)
  set(Number.isFinite(n) ? n : props.modelValue)
}
</script>

<template>
  <div class="flex items-center rounded-2xl bg-wine-50 dark:bg-night-line" :class="size === 'sm' ? 'h-10' : 'h-12'">
    <button type="button" class="grid h-full aspect-square place-items-center rounded-2xl text-wine-800 transition active:bg-wine-100 dark:text-wine-100 dark:active:bg-wine-900"
      :aria-label="modelValue === 1 && !min ? 'Убрать из заказа' : 'Меньше'" @click="set(modelValue - 1)">
      <Icon :name="modelValue === 1 && !min ? 'trash' : 'minus'" :size="18" />
    </button>
    <input v-model="draft" inputmode="numeric" pattern="[0-9]*" aria-label="Количество"
      class="w-full min-w-0 bg-transparent text-center font-semibold tabular-nums text-wine-900 outline-none dark:text-white"
      @blur="commit" @keydown.enter="($event.target as HTMLInputElement).blur()" />
    <button type="button" class="grid h-full aspect-square place-items-center rounded-2xl text-wine-800 transition active:bg-wine-100 dark:text-wine-100 dark:active:bg-wine-900"
      aria-label="Больше" @click="set(modelValue + 1)">
      <Icon name="plus" :size="18" />
    </button>
  </div>
</template>
