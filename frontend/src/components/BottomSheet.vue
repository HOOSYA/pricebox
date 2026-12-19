<script setup lang="ts">
// Шторка снизу. Шапка с названием и крестиком закреплена — закрыть можно всегда, даже когда клавиатура
// заняла пол-экрана; закрывается и свайпом вниз за шапку, и кнопкой «Назад»/Esc.
// При вводе поле прокручивается к верху шторки — под ним видно результаты (поиск замены и т. п.).
import { onBeforeUnmount, ref, watch } from 'vue'
import Icon from './Icon.vue'

const props = defineProps<{ open: boolean; title?: string; wide?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const body = ref<HTMLElement | null>(null)
const drag = ref(0)
let y0: number | null = null

function start(e: TouchEvent) { y0 = e.touches[0].clientY }
function move(e: TouchEvent) { if (y0 !== null) drag.value = Math.max(0, e.touches[0].clientY - y0) }
function end() {
  if (drag.value > 80) emit('close')
  drag.value = 0; y0 = null
}
function onFocus(e: FocusEvent) {
  const el = e.target as HTMLElement
  if (!/^(INPUT|TEXTAREA)$/.test(el.tagName) || el.closest('[data-sheet-pin]') || !matchMedia('(pointer: coarse)').matches) return
  // клавиатура открывается ~300 мс — после этого подтягиваем поле к верху области прокрутки
  setTimeout(() => {
    const b = body.value
    if (!b || document.activeElement !== el) return
    const top = el.getBoundingClientRect().top - b.getBoundingClientRect().top + b.scrollTop - 8
    b.scrollTo({ top, behavior: 'smooth' })
  }, 320)
}
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close') }
// Страница под шторкой не прокручивается; открытых шторок может быть несколько — считаем их
let locked = false
function lock(on: boolean) {
  if (on === locked) return
  locked = on
  const w = window as unknown as { __sheets?: number }
  w.__sheets = Math.max(0, (w.__sheets ?? 0) + (on ? 1 : -1))
  document.documentElement.classList.toggle('sheet-open', w.__sheets > 0)
  if (on) document.addEventListener('keydown', onKey)
  else document.removeEventListener('keydown', onKey)
}
watch(() => props.open, lock, { immediate: true })
onBeforeUnmount(() => lock(false))
</script>

<template>
  <Teleport to="body">
    <Transition name="fade"><div v-if="open" class="fixed inset-0 z-[70] bg-wine-950/40 backdrop-blur-[2px]" @click="emit('close')" /></Transition>
    <Transition name="sheet">
      <section v-if="open" role="dialog" aria-modal="true" :aria-label="title"
        class="fixed inset-x-0 z-[70] mx-auto flex flex-col rounded-t-4xl bg-cream shadow-lift dark:bg-night-card"
        :class="[wide ? 'max-w-4xl' : 'max-w-xl', drag ? '' : 'transition-transform']"
        :style="{ bottom: 'var(--kb, 0px)', maxHeight: 'min(90dvh, calc(var(--vvh, 100dvh) - 8px))', transform: drag ? `translateY(${drag}px)` : undefined }">
        <header class="shrink-0 cursor-grab touch-none px-5 pt-2.5" @touchstart.passive="start" @touchmove.passive="move" @touchend="end" @touchcancel="end">
          <div class="mx-auto h-1.5 w-10 rounded-full bg-wine-200 dark:bg-night-line" />
          <div class="flex items-start gap-3 pb-3 pt-2">
            <h2 class="h-serif line-clamp-2 min-w-0 flex-1 text-xl leading-tight sm:text-2xl">{{ title }}</h2>
            <button type="button" class="-mr-2 -mt-1 grid h-11 w-11 shrink-0 place-items-center rounded-full bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100"
              aria-label="Закрыть" @click="emit('close')"><Icon name="x" :size="20" /></button>
          </div>
        </header>
        <div ref="body" class="nice-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-5" :style="{ paddingBottom: 'calc(var(--safe-bottom) + 20px)' }" @focusin="onFocus">
          <slot />
        </div>
      </section>
    </Transition>
  </Teleport>
</template>
