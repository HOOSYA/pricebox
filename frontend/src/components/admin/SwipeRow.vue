<script setup lang="ts">
// Строка со свайпом: вправо — основное действие, влево — меню. Защита от случайных касаний:
// - нужно провести не меньше 40% ширины (и ≥ 90 px) почти горизонтально;
// - касание ладонью/щекой (большое пятно контакта) и два пальца одновременно — игнорируются;
// - вертикальная прокрутка не мешает: жест начинается, только когда палец явно ушёл вбок.
import { ref } from 'vue'

const props = defineProps<{ disabled?: boolean; rightLabel: string; leftLabel: string; rightTone?: 'ok' | 'undo' }>()
const emit = defineEmits<{ right: []; left: [] }>()

const el = ref<HTMLElement | null>(null)
const dx = ref(0)
const anim = ref(false)
let x0 = 0, y0 = 0, pid: number | null = null, mode: 'idle' | 'h' | 'v' = 'idle', touches = 0

const big = (e: PointerEvent) => (e.width || 0) > 46 || (e.height || 0) > 46  // ладонь, щека, прижатый телефон

function down(e: PointerEvent) {
  touches++
  if (props.disabled || touches > 1 || big(e)) return cancel()
  pid = e.pointerId; x0 = e.clientX; y0 = e.clientY; mode = 'idle'; anim.value = false
}
function move(e: PointerEvent) {
  if (e.pointerId !== pid) return
  if (big(e)) return cancel()
  const ddx = e.clientX - x0, ddy = e.clientY - y0
  if (mode === 'idle') {
    if (Math.abs(ddy) > 12 && Math.abs(ddy) > Math.abs(ddx)) { mode = 'v'; return }
    if (Math.abs(ddx) > 14 && Math.abs(ddx) > Math.abs(ddy) * 1.6) { mode = 'h'; el.value?.setPointerCapture(e.pointerId) }
  }
  if (mode === 'h') dx.value = ddx
}
function up(e: PointerEvent) {
  touches = Math.max(0, touches - 1)
  if (e.pointerId !== pid) return
  const w = el.value?.offsetWidth || 320
  const need = Math.max(90, w * 0.4)
  if (mode === 'h' && dx.value > need) { navigator.vibrate?.(30); emit('right') }
  else if (mode === 'h' && dx.value < -need) { navigator.vibrate?.(30); emit('left') }
  cancel()
}
function cancel() { pid = null; mode = 'idle'; anim.value = true; dx.value = 0 }
function lost() { touches = 0; cancel() }
const passed = (dir: 1 | -1) => dir * dx.value > Math.max(90, (el.value?.offsetWidth || 320) * 0.4)
</script>

<template>
  <div ref="el" class="relative touch-pan-y select-none overflow-hidden" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="lost" @lostpointercapture="lost">
    <!-- подложки -->
    <div v-show="dx > 0" class="absolute inset-0 flex items-center pl-5 text-sm font-bold text-white transition-colors"
      :class="passed(1) ? (rightTone === 'undo' ? 'bg-wine-500' : 'bg-emerald-600') : 'bg-emerald-600/45'">{{ rightLabel }}</div>
    <div v-show="dx < 0" class="absolute inset-0 flex items-center justify-end pr-5 text-sm font-bold text-white transition-colors"
      :class="passed(-1) ? 'bg-amber-600' : 'bg-amber-500/45'">{{ leftLabel }}</div>
    <div class="relative bg-white dark:bg-night-card" :class="anim ? 'transition-transform duration-200' : ''" :style="{ transform: `translate3d(${dx}px,0,0)` }">
      <slot />
    </div>
  </div>
</template>
