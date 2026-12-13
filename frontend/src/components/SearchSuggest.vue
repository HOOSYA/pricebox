<script setup lang="ts">
// Живые подсказки поиска на телефоне: пока открыта клавиатура, крупная сетка карточек не видна —
// показываем компактный список (фото, название, цена, «В заказ») ровно в видимой области над клавиатурой.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '@/api/client'
import type { Product } from '@/api/types'
import { money, packPrice, perUnitShort, itemIcon } from '@/api/format'
import { useCart } from '@/stores/cart'
import { useInfo } from '@/stores/info'
import { haptic } from '@/composables/telegram'
import Icon from './Icon.vue'

const props = defineProps<{ q: string; open: boolean; anchor: HTMLElement | null }>()
const emit = defineEmits<{ all: []; close: [] }>()
const panel = ref<HTMLElement | null>(null)
const cart = useCart()
const info = useInfo()
const items = ref<Product[]>([])
const total = ref(0)
const loading = ref(false)
const box = ref({ top: 0, height: 0 })
const query = computed(() => props.q.trim())
const visible = computed(() => props.open && query.value.length >= 2)

let ctrl: AbortController | null = null
let t: ReturnType<typeof setTimeout>
watch([query, () => props.open], () => {
  clearTimeout(t)
  if (!visible.value) return
  t = setTimeout(async () => {
    ctrl?.abort(); ctrl = new AbortController(); loading.value = true
    try {
      const r = await api<{ items: Product[]; total: number }>('/catalog/products', { query: { q: query.value, limit: 12 }, signal: ctrl.signal })
      items.value = r.items; total.value = r.total
    } catch { /* прервано */ } finally { loading.value = false }
  }, 180)
}, { immediate: true })

function place() {
  const a = props.anchor?.getBoundingClientRect()
  if (!a) return
  const vv = window.visualViewport
  const bottom = vv ? vv.offsetTop + vv.height : window.innerHeight
  box.value = { top: Math.round(a.bottom + 6), height: Math.max(120, Math.round(bottom - a.bottom - 12)) }
}
watch(visible, (v) => v && place())
// Тап мимо списка и поля — закрыть (сам тап по списку фокус с поля не снимает и список не прячет)
function outside(e: PointerEvent) {
  const el = e.target as Node
  if (visible.value && !panel.value?.contains(el) && !props.anchor?.contains(el)) emit('close')
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  window.visualViewport?.addEventListener('resize', place)
  window.visualViewport?.addEventListener('scroll', place)
  window.addEventListener('scroll', place, { passive: true })
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside)
  window.visualViewport?.removeEventListener('resize', place)
  window.visualViewport?.removeEventListener('scroll', place)
  window.removeEventListener('scroll', place)
})

const price = (p: Product) => (p.price_hidden ? null : p.pack_qty && p.pack_qty > 1 && p.price_per_stem != null
  ? `${money(p.price_per_stem)} / ${perUnitShort.value}` : money(packPrice(p)))
function add(p: Product, d: number) {
  haptic(d > 0 ? 'success' : undefined)
  cart.set(p, Math.max(0, cart.qtyOf(p.id) + d), info.info?.price?.version_id ?? null)
}
</script>

<template>
  <Teleport to="body">
    <div v-if="visible" ref="panel" class="fixed inset-x-2 z-[45] flex flex-col overflow-hidden rounded-3xl bg-white shadow-lift ring-1 ring-wine-100 dark:bg-night-card dark:ring-night-line"
      :style="{ top: box.top + 'px', maxHeight: box.height + 'px' }" @mousedown.prevent>
      <ul class="nice-scroll min-h-0 flex-1 divide-y divide-wine-50 overflow-y-auto overscroll-contain dark:divide-night-line">
        <li v-if="!items.length" class="px-4 py-5 text-center text-sm muted">{{ loading ? 'Ищем…' : 'Ничего не нашлось' }}</li>
        <li v-for="p in items" :key="p.id" class="flex items-center gap-3 px-3 py-2">
          <img v-if="p.image?.thumb || p.image?.card" :src="(p.image.thumb || p.image.card)!" alt="" class="h-12 w-12 shrink-0 rounded-xl object-cover" loading="lazy" />
          <span v-else class="grid h-12 w-12 shrink-0 place-items-center rounded-xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" :size="18" /></span>
          <div class="min-w-0 flex-1">
            <p class="line-clamp-2 text-[13px] font-medium leading-snug">{{ p.title }}</p>
            <p class="text-xs font-semibold tabular-nums text-wine-800 dark:text-wine-100">{{ price(p) ?? 'Цена после входа' }}</p>
          </div>
          <template v-if="!p.price_hidden">
            <div v-if="cart.qtyOf(p.id)" class="flex h-9 shrink-0 items-center rounded-xl bg-wine-50 dark:bg-night-line">
              <button type="button" class="grid h-9 w-9 place-items-center" aria-label="Меньше" @click="add(p, -1)"><Icon name="minus" :size="16" /></button>
              <span class="w-6 text-center text-sm font-semibold tabular-nums">{{ cart.qtyOf(p.id) }}</span>
              <button type="button" class="grid h-9 w-9 place-items-center" aria-label="Больше" @click="add(p, 1)"><Icon name="plus" :size="16" /></button>
            </div>
            <button v-else type="button" class="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-wine-700 text-white dark:bg-wine-600" aria-label="В заказ" @click="add(p, 1)">
              <Icon name="plus" :size="18" />
            </button>
          </template>
        </li>
      </ul>
      <button v-if="total" type="button" class="flex h-12 shrink-0 items-center justify-center gap-1 border-t border-wine-50 text-sm font-semibold text-wine-700 dark:border-night-line dark:text-wine-200"
        @click="emit('all')">Показать все {{ total }}<Icon name="chevron" :size="16" /></button>
    </div>
  </Teleport>
</template>
