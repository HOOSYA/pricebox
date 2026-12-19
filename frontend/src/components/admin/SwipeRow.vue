<script setup lang="ts">
// Строка со свайпом: вправо — основное действие, влево — меню. Защита от случайных касаний:
// - нужно провести не меньше трети ширины (и ≥ 80 px) почти горизонтально;
// - касание ладонью/щекой (очень большое пятно контакта) и два пальца одновременно — игнорируются;
// Короткое касание без сдвига — событие tap (открыть меню строки кнопками, если свайп неудобен).
// - вертикальная прокрутка не мешает: жест начинается, только когда палец явно ушёл вбок.
import { ref } from 'vue'

const props = defineProps<{ disabled?: boolean; rightLabel: string; leftLabel: string; rightTone?: 'ok' | 'undo' }>()
const emit = defineEmits<{ right: []; left: []; tap: [] }>()

const el = ref<HTMLElement | null>(null)
const dx = ref(0)
const anim = ref(false)
let x0 = 0, y0 = 0, moved = false, pid: number | null = null, mode: 'idle' | 'h' | 'v' = 'idle'

// Ладонь, щека, прижатый телефон. Палец на части Android-телефонов даёт пятно 40–70 px, поэтому порог высокий
const big = (e: PointerEvent) => e.pointerType === 'touch' && (e.width || 0) > 110 && (e.height || 0) > 110
const need = () => Math.max(80, (el.value?.offsetWidth || 320) / 3)

function down(e: PointerEvent) {
  if (!e.isPrimary) return cancel()  // второй палец — отменяем жест
  if (props.disabled || big(e)) return
  pid = e.pointerId; x0 = e.clientX; y0 = e.clientY; moved = false; mode = 'idle'; anim.value = false
}
function move(e: PointerEvent) {
  if (e.pointerId !== pid) return
  if (big(e)) return cancel()
  const ddx = e.clientX - x0, ddy = e.clientY - y0
  if (mode === 'idle') {
    if (Math.abs(ddx) > 8 || Math.abs(ddy) > 8) moved = true
    if (Math.abs(ddy) > 12 && Math.abs(ddy) > Math.abs(ddx)) { mode = 'v'; return }
    if (Math.abs(ddx) > 12 && Math.abs(ddx) > Math.abs(ddy) * 1.4) {
      mode = 'h'
      try { el.value?.setPointerCapture(e.pointerId) } catch { /* палец уже отпущен */ }
    }
  }
  if (mode === 'h') dx.value = ddx
}
function up(e: PointerEvent) {
  if (e.pointerId !== pid) return
  const n = need()
  if (mode === 'h' && dx.value > n) { navigator.vibrate?.(30); emit('right') }
  else if (mode === 'h' && dx.value < -n) { navigator.vibrate?.(30); emit('left') }
  cancel()
}
function cancel() { pid = null; mode = 'idle'; anim.value = true; dx.value = 0 }
function lost() { moved = true; cancel() }
// Касание без сдвига — обычный клик (надёжнее, чем считать по pointerup)
function click() { if (!moved && !props.disabled) emit('tap'); moved = false }
// Захват пальца переходит от вложенного элемента к строке — это не отмена жеста (на телефоне свайп из-за этого сбрасывался)
function lostCapture(e: PointerEvent) { if (e.target === el.value && e.pointerId === pid) lost() }
const passed = (dir: 1 | -1) => dir * dx.value > need()
</script>

<template>
  <div ref="el" class="relative touch-pan-y select-none overflow-hidden" @pointerdown="down" @click="click" @pointermove="move" @pointerup="up" @pointercancel="lost" @lostpointercapture="lostCapture">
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
