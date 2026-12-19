<script setup lang="ts">
// Панель поверх страницы: на компьютере выезжает справа, на телефоне — на весь экран.
// Закрывается крестиком, Esc, кликом по фону.
import { onBeforeUnmount, watch } from 'vue'
import Icon from './Icon.vue'
import { lockScroll } from '@/composables/keyboard'

const props = defineProps<{ open: boolean; title?: string; subtitle?: string; width?: string }>()
const emit = defineEmits<{ close: [] }>()
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close') }
// iPhone: страница под панелью не прокручивается при клавиатуре (иначе панель с полем ввода уезжает)
let locked = false
const lock = (v: boolean) => { if (v !== locked) { locked = v; lockScroll(v) } }
watch(() => props.open, (v) => {
  lock(v)
  document.documentElement.classList.toggle('sheet-open', v)
  v ? document.addEventListener('keydown', onKey) : document.removeEventListener('keydown', onKey)
}, { immediate: true })
onBeforeUnmount(() => { lock(false); document.documentElement.classList.remove('sheet-open'); document.removeEventListener('keydown', onKey) })
</script>

<template>
  <Teleport to="body">
    <Transition name="so-fade"><div v-if="open" class="fixed inset-0 z-[60] bg-wine-950/30 backdrop-blur-[2px]" @click="emit('close')" /></Transition>
    <Transition name="so-slide">
      <aside v-if="open" class="vv-fit fixed inset-y-0 right-0 z-[61] flex w-full flex-col bg-cream shadow-lift dark:bg-night sm:rounded-l-3xl"
        :style="{ maxWidth: width || '480px' }" role="dialog" :aria-label="title">
        <header class="flex shrink-0 items-center gap-3 border-b border-wine-100 px-4 py-3 dark:border-night-line sm:px-5" :style="{ paddingTop: 'max(var(--safe-top), 12px)' }">
          <div class="min-w-0 flex-1">
            <slot name="title"><p class="truncate font-semibold">{{ title }}</p><p v-if="subtitle" class="truncate text-xs muted">{{ subtitle }}</p></slot>
          </div>
          <slot name="actions" />
          <button type="button" class="grid h-10 w-10 shrink-0 place-items-center rounded-full transition hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Закрыть" @click="emit('close')"><Icon name="x" /></button>
        </header>
        <div class="min-h-0 flex-1"><slot /></div>
      </aside>
    </Transition>
  </Teleport>
</template>

<style>
.so-fade-enter-active, .so-fade-leave-active { transition: opacity .2s ease; }
.so-fade-enter-from, .so-fade-leave-to { opacity: 0; }
.so-slide-enter-active, .so-slide-leave-active { transition: transform .28s cubic-bezier(.2,.8,.2,1); }
.so-slide-enter-from, .so-slide-leave-to { transform: translateX(100%); }
</style>
