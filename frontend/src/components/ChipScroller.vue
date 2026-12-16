<script setup lang="ts">
// Горизонтальная лента чипсов: свайп пальцем, колесо мыши, стрелки на десктопе,
// плавные края и автопрокрутка к выбранному элементу.
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from './Icon.vue'

const props = defineProps<{ activeKey?: unknown; flushLg?: boolean }>()
const el = ref<HTMLElement | null>(null)
const canLeft = ref(false)
const canRight = ref(false)

function update() {
  const e = el.value
  if (!e) return
  canLeft.value = e.scrollLeft > 4
  canRight.value = e.scrollLeft + e.clientWidth < e.scrollWidth - 4
}
function by(dir: 1 | -1) { el.value?.scrollBy({ left: dir * el.value.clientWidth * 0.7, behavior: 'smooth' }) }
function onWheel(ev: WheelEvent) {
  const e = el.value
  if (!e || e.scrollWidth <= e.clientWidth) return
  // Вертикальное колесо мыши прокручивает ленту вбок; трекпад с горизонтальным жестом работает как есть
  if (Math.abs(ev.deltaY) > Math.abs(ev.deltaX)) {
    const atStart = e.scrollLeft <= 0 && ev.deltaY < 0
    const atEnd = e.scrollLeft + e.clientWidth >= e.scrollWidth - 1 && ev.deltaY > 0
    if (atStart || atEnd) return
    ev.preventDefault()
    e.scrollLeft += ev.deltaY
  }
}
async function revealActive() {
  await nextTick()
  const a = el.value?.querySelector<HTMLElement>('[data-active="true"]')
  a?.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' })
}
let ro: ResizeObserver | undefined
onMounted(() => {
  update()
  ro = new ResizeObserver(update)
  if (el.value) { ro.observe(el.value); Array.from(el.value.children).forEach((c) => ro!.observe(c as Element)) }
  revealActive()
})
onBeforeUnmount(() => ro?.disconnect())
watch(() => props.activeKey, revealActive)
defineExpose({ update })
</script>

<template>
  <div class="relative">
    <div ref="el" class="no-scrollbar flex snap-x gap-2 overflow-x-auto overscroll-x-contain scroll-smooth scroll-px-4 px-4" :class="{ 'lg:px-0 lg:scroll-px-0': flushLg }"
      style="touch-action: pan-x pan-y; -webkit-overflow-scrolling: touch" @scroll.passive="update" @wheel="onWheel">
      <slot />
      <span class="w-1 shrink-0" aria-hidden="true" />
    </div>
    <div v-show="canLeft" class="pointer-events-none absolute inset-y-0 left-0 w-10 bg-gradient-to-r from-cream to-transparent dark:from-night" />
    <div v-show="canRight" class="pointer-events-none absolute inset-y-0 right-0 w-10 bg-gradient-to-l from-cream to-transparent dark:from-night" />
    <button v-show="canLeft" type="button" class="absolute left-1 top-1/2 hidden h-8 w-8 -translate-y-1/2 place-items-center rounded-full bg-white text-wine-800 shadow-card hover:bg-wine-50 dark:bg-night-card dark:text-wine-100 md:grid"
      aria-label="Прокрутить влево" @click="by(-1)"><Icon name="back" :size="16" /></button>
    <button v-show="canRight" type="button" class="absolute right-1 top-1/2 hidden h-8 w-8 -translate-y-1/2 place-items-center rounded-full bg-white text-wine-800 shadow-card hover:bg-wine-50 dark:bg-night-card dark:text-wine-100 md:grid"
      aria-label="Прокрутить вправо" @click="by(1)"><Icon name="chevron" :size="16" /></button>
  </div>
</template>
