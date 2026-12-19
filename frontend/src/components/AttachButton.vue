<script setup lang="ts">
// Кнопка «+» у поля ввода чата: «Сфотографировать» (сразу камера), «Из галереи», для менеджера — «Быстрые ответы».
// Камера и галерея — разные поля выбора файла: на Android 14+ поле без capture открывает только галерею.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'

const props = withDefaults(defineProps<{ disabled?: boolean; multiple?: boolean; quick?: boolean; up?: boolean }>(),
  { disabled: false, multiple: true, quick: false, up: true })
const emit = defineEmits<{ files: [files: File[]]; quick: [] }>()
const open = ref(false)
const root = ref<HTMLElement | null>(null)
const cam = ref<HTMLInputElement | null>(null)
const gal = ref<HTMLInputElement | null>(null)

function take(e: Event) {
  const el = e.target as HTMLInputElement
  const files = Array.from(el.files ?? [])
  el.value = ''
  if (files.length) emit('files', files)
}
function act(k: 'cam' | 'gal' | 'quick') {
  open.value = false
  if (k === 'cam') cam.value?.click()
  else if (k === 'gal') gal.value?.click()
  else { (document.activeElement as HTMLElement | null)?.blur?.(); emit('quick') }
}
const outside = (e: Event) => { if (open.value && root.value && !root.value.contains(e.target as Node)) open.value = false }
onMounted(() => document.addEventListener('pointerdown', outside))
onBeforeUnmount(() => document.removeEventListener('pointerdown', outside))
defineExpose({ camera: () => cam.value?.click(), gallery: () => gal.value?.click() })
</script>

<template>
  <div ref="root" class="relative shrink-0">
    <button type="button" class="grid h-11 w-11 place-items-center rounded-2xl bg-wine-50 text-wine-800 transition hover:bg-wine-100 disabled:opacity-40 dark:bg-night-line dark:text-wine-100"
      :class="open ? 'bg-wine-100 dark:bg-night-card' : ''" :disabled="disabled && !quick" :aria-expanded="open" aria-label="Фото и быстрые ответы"
      @mousedown.prevent @click="open = !open">
      <Icon name="plus" :size="22" class="transition-transform" :class="open ? 'rotate-45' : ''" />
    </button>
    <Transition name="fade">
      <div v-if="open" class="absolute left-0 z-30 w-60 rounded-2xl bg-white p-1.5 shadow-lift dark:bg-night-card dark:ring-1 dark:ring-night-line"
        :class="up ? 'bottom-14' : 'top-14'" role="menu">
        <button type="button" role="menuitem" class="flex h-12 w-full items-center gap-3 rounded-xl px-3 text-left text-[15px] font-medium hover:bg-wine-50 disabled:opacity-40 dark:hover:bg-night-line"
          :disabled="disabled" @mousedown.prevent @click="act('cam')"><Icon name="camera" :size="20" class="text-wine-700 dark:text-wine-300" />Сфотографировать</button>
        <button type="button" role="menuitem" class="flex h-12 w-full items-center gap-3 rounded-xl px-3 text-left text-[15px] font-medium hover:bg-wine-50 disabled:opacity-40 dark:hover:bg-night-line"
          :disabled="disabled" @mousedown.prevent @click="act('gal')"><Icon name="image" :size="20" class="text-wine-700 dark:text-wine-300" />Фото из галереи</button>
        <button v-if="quick" type="button" role="menuitem" class="flex h-12 w-full items-center gap-3 rounded-xl px-3 text-left text-[15px] font-medium hover:bg-wine-50 dark:hover:bg-night-line"
          @mousedown.prevent @click="act('quick')"><Icon name="bolt" :size="20" class="text-wine-700 dark:text-wine-300" />Быстрые ответы</button>
      </div>
    </Transition>
    <input ref="cam" type="file" accept="image/*" capture="environment" class="hidden" @change="take" />
    <input ref="gal" type="file" accept="image/*" :multiple="multiple" class="hidden" @change="take" />
  </div>
</template>
