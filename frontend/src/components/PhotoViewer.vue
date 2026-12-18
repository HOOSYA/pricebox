<script setup lang="ts">
// Просмотр фото карточки на весь экран: свайп влево/вправо — другое фото, щипок или двойное касание — увеличить
// (до 3×), свайп вниз или крестик — закрыть. Сначала показываем лёгкий кадр (card), при увеличении — полный.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '@/api/client'
import Icon from './Icon.vue'

const props = defineProps<{ productId: number | null; title?: string; first?: string }>()
const emit = defineEmits<{ close: [] }>()

const photos = ref<{ card: string; full: string }[]>([])
const i = ref(0)
const scale = ref(1)
const tx = ref(0), ty = ref(0)
const dx = ref(0), dy = ref(0)  // свайп без увеличения
const full = ref<Record<number, boolean>>({})
let anim = true

watch(() => props.productId, async (id) => {
  photos.value = []; i.value = 0; reset(); full.value = {}
  if (!id) return
  if (props.first) photos.value = [{ card: props.first, full: props.first }]
  document.documentElement.classList.add('sheet-open')
  try {
    const d = await api<{ gallery: { card: string; full: string }[] }>(`/catalog/products/${id}`)
    if (d.gallery?.length) photos.value = d.gallery
  } catch { /* остаётся первое фото */ }
}, { immediate: true })
watch(() => props.productId, (id) => { if (!id) document.documentElement.classList.remove('sheet-open') })
onBeforeUnmount(() => document.documentElement.classList.remove('sheet-open'))

function reset() { scale.value = 1; tx.value = 0; ty.value = 0; dx.value = 0; dy.value = 0 }
function go(k: number) {
  const n = i.value + k
  if (n < 0 || n >= photos.value.length) return
  i.value = n; reset()
}
const src = computed(() => {
  const p = photos.value[i.value]
  if (!p) return ''
  return full.value[i.value] ? p.full : p.card
})
watch(scale, (s) => { if (s > 1.2) full.value[i.value] = true })

// ---- жесты
let start: { x: number; y: number; t: number } | null = null
let pinch: { d: number; s: number; cx: number; cy: number; tx: number; ty: number } | null = null
let pan: { x: number; y: number; tx: number; ty: number; t: number } | null = null
let lastTap = 0
const dist = (t: TouchList) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY)
function clampPan() {
  const w = window.innerWidth, h = window.innerHeight
  const mx = (w * (scale.value - 1)) / 2, my = (h * (scale.value - 1)) / 2
  tx.value = Math.max(-mx, Math.min(mx, tx.value)); ty.value = Math.max(-my, Math.min(my, ty.value))
}
function onStart(e: TouchEvent) {
  anim = false
  if (e.touches.length === 2) {
    pinch = { d: dist(e.touches), s: scale.value, cx: (e.touches[0].clientX + e.touches[1].clientX) / 2,
      cy: (e.touches[0].clientY + e.touches[1].clientY) / 2, tx: tx.value, ty: ty.value }
    start = null; pan = null
    return
  }
  const t = e.touches[0]
  if (scale.value > 1) pan = { x: t.clientX, y: t.clientY, tx: tx.value, ty: ty.value, t: Date.now() }
  else start = { x: t.clientX, y: t.clientY, t: Date.now() }
}
function onMove(e: TouchEvent) {
  if (pinch && e.touches.length === 2) {
    e.preventDefault()
    scale.value = Math.max(1, Math.min(3, pinch.s * (dist(e.touches) / pinch.d)))
    const cx = (e.touches[0].clientX + e.touches[1].clientX) / 2, cy = (e.touches[0].clientY + e.touches[1].clientY) / 2
    tx.value = pinch.tx + (cx - pinch.cx); ty.value = pinch.ty + (cy - pinch.cy)
    clampPan()
    return
  }
  const t = e.touches[0]
  if (pan) {
    e.preventDefault()
    tx.value = pan.tx + (t.clientX - pan.x); ty.value = pan.ty + (t.clientY - pan.y)
    clampPan()
  } else if (start) {
    dx.value = t.clientX - start.x; dy.value = t.clientY - start.y
    if (Math.abs(dx.value) > Math.abs(dy.value)) dy.value = 0
    else { dx.value = 0; dy.value = Math.max(0, dy.value) }
  }
}
function onEnd(e: TouchEvent) {
  anim = true
  if (pinch) {
    if (e.touches.length < 2) { pinch = null; if (scale.value < 1.05) reset() }
    return
  }
  if (pan) {
    // двойное касание по увеличенному фото — обратно к обычному размеру
    const still = Math.abs(tx.value - pan.tx) < 8 && Math.abs(ty.value - pan.ty) < 8 && Date.now() - pan.t < 250
    pan = null
    if (still) { const now = Date.now(); if (now - lastTap < 300) { reset(); lastTap = 0 } else lastTap = now }
    return
  }
  if (!start) return
  const quick = Date.now() - start.t < 250 && Math.abs(dx.value) < 8 && Math.abs(dy.value) < 8
  if (dy.value > 110) emit('close')
  else if (dx.value < -60) go(1)
  else if (dx.value > 60) go(-1)
  else if (quick) {
    const now = Date.now()
    if (now - lastTap < 300) { scale.value = 2; lastTap = 0 } else lastTap = now
  }
  dx.value = 0; dy.value = 0; start = null
}
function onDouble() { if (scale.value > 1) reset(); else scale.value = 2 }
function onKey(e: KeyboardEvent) {
  if (!props.productId) return
  if (e.key === 'Escape') emit('close')
  if (e.key === 'ArrowRight') go(1)
  if (e.key === 'ArrowLeft') go(-1)
}
window.addEventListener('keydown', onKey)
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
const imgStyle = computed(() => ({
  transform: `translate3d(${tx.value + dx.value}px, ${ty.value + dy.value}px, 0) scale(${scale.value})`,
  transition: anim ? 'transform .22s ease' : 'none',
}))
const backdrop = computed(() => Math.max(0.35, 1 - dy.value / 400))
</script>

<template>
  <Teleport to="body">
    <Transition name="fade">
      <div v-if="productId" class="no-save fixed inset-0 z-[70] select-none touch-none" :style="{ background: `rgba(10,5,7,${backdrop})` }"
        role="dialog" aria-modal="true" :aria-label="title || 'Фото'" @contextmenu.prevent>
        <div class="absolute inset-0 grid place-items-center overflow-hidden" @touchstart="onStart" @touchmove="onMove" @touchend="onEnd" @touchcancel="onEnd"
          @dblclick="onDouble" @click.self="scale === 1 && emit('close')">
          <img v-if="src" :key="i" :src="src" :alt="title" draggable="false" class="max-h-full max-w-full object-contain will-change-transform" :style="imgStyle"
/>
        </div>
        <div class="pointer-events-none absolute inset-x-0 top-0 flex items-center gap-3 px-4 pb-6 text-white"
          :style="{ paddingTop: 'calc(var(--safe-top) + 10px)', background: 'linear-gradient(rgba(0,0,0,.45), transparent)' }">
          <p class="min-w-0 flex-1 truncate text-sm font-semibold">{{ title }}</p>
          <span v-if="photos.length > 1" class="text-xs font-semibold tabular-nums opacity-80">{{ i + 1 }} / {{ photos.length }}</span>
          <button type="button" class="pointer-events-auto grid h-10 w-10 place-items-center rounded-full bg-white/15 backdrop-blur" aria-label="Закрыть" @click="emit('close')">
            <Icon name="x" :size="20" /></button>
        </div>
        <template v-if="photos.length > 1">
          <button v-if="i > 0" type="button" class="absolute left-3 top-1/2 hidden h-11 w-11 -translate-y-1/2 place-items-center rounded-full bg-white/15 text-white sm:grid" aria-label="Предыдущее фото" @click="go(-1)"><Icon name="back" /></button>
          <button v-if="i < photos.length - 1" type="button" class="absolute right-3 top-1/2 hidden h-11 w-11 -translate-y-1/2 place-items-center rounded-full bg-white/15 text-white sm:grid" aria-label="Следующее фото" @click="go(1)"><Icon name="chevron" /></button>
          <div class="pointer-events-none absolute inset-x-0 flex justify-center gap-1.5" :style="{ bottom: 'calc(var(--safe-bottom) + 18px)' }">
            <span v-for="(_, k) in photos" :key="k" class="h-1.5 rounded-full bg-white transition-all" :class="k === i ? 'w-5' : 'w-1.5 opacity-50'" />
          </div>
        </template>
      </div>
    </Transition>
  </Teleport>
</template>
