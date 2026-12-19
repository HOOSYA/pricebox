<script setup lang="ts">
// Аватарка клиента: фото из Telegram / MAX / VK (хранится у нас), иначе — инициалы на цветном кружке.
import { computed, ref, watch } from 'vue'

const props = withDefaults(defineProps<{ name?: string | null; src?: string | null; id?: number; size?: number; active?: boolean }>(),
  { name: null, src: null, id: 0, size: 44, active: false })
const PALETTE = ['bg-rose-100 text-rose-800', 'bg-sky-100 text-sky-800', 'bg-amber-100 text-amber-800', 'bg-emerald-100 text-emerald-800', 'bg-violet-100 text-violet-800', 'bg-teal-100 text-teal-800']
const broken = ref(false)
watch(() => props.src, () => (broken.value = false))
const initials = computed(() => (props.name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase())
const cls = computed(() => props.active ? 'bg-white/20 text-white' : PALETTE[props.id % PALETTE.length] + ' dark:bg-night-line dark:text-wine-100')
</script>

<template>
  <img v-if="src && !broken" :src="src" alt="" loading="lazy" decoding="async" class="shrink-0 rounded-full bg-wine-50 object-cover dark:bg-night-line"
    :style="{ width: size + 'px', height: size + 'px' }" @error="broken = true" />
  <span v-else class="grid shrink-0 place-items-center rounded-full font-bold" :class="cls"
    :style="{ width: size + 'px', height: size + 'px', fontSize: Math.round(size * 0.32) + 'px' }">{{ initials }}</span>
</template>
