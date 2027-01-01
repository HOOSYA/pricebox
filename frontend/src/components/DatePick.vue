<script setup lang="ts">
// Выбор даты получения плитками: только разрешённые дни недели (системный календарь не умеет запрещать дни).
import { computed, ref, watch } from 'vue'
import { weekday } from '@/composables/delivery'

const props = withDefaults(defineProps<{ days?: number[]; required?: boolean; horizon?: number }>(), { days: () => [0, 1, 2, 3, 4, 5, 6], required: false, horizon: 60 })
const model = defineModel<string>({ required: true })
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const WD = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс']
const MON = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек']

const dates = computed(() => {
  const out: { v: string; wd: string; d: number; m: string; rel: string }[] = []
  const t = new Date(); t.setHours(12, 0, 0, 0)
  for (let i = 0; i <= props.horizon; i++) {
    const d = new Date(t.getTime() + i * 864e5)
    if (!props.days.includes(weekday(d))) continue
    out.push({ v: iso(d), wd: WD[weekday(d)], d: d.getDate(), m: MON[d.getMonth()], rel: i === 0 ? 'сегодня' : i === 1 ? 'завтра' : '' })
  }
  return out
})
const more = ref(false)
const shown = computed(() => (more.value ? dates.value : dates.value.slice(0, props.required ? 8 : 7)))
// выбранная дата стала недоступной (сменили способ получения) — сбрасываем
watch(() => [props.days, dates.value], () => { if (model.value && !dates.value.some((x) => x.v === model.value)) model.value = '' }, { immediate: true })
const daysText = computed(() => props.days.length === 7 ? '' : `Только ${props.days.map((i) => WD[i]).join(', ')}`)
</script>

<template>
  <div>
    <p v-if="daysText" class="mb-2 text-xs font-medium text-wine-800 dark:text-wine-200">{{ daysText }}</p>
    <div class="grid grid-cols-4 gap-2" role="radiogroup" aria-label="Дата получения">
      <button v-if="!required" type="button" role="radio" :aria-checked="!model"
        class="flex min-h-[60px] flex-col items-center justify-center rounded-2xl border-2 px-1 text-center text-[13px] font-semibold transition active:scale-[.98]"
        :class="!model ? 'border-wine-700 bg-wine-50 text-wine-800 dark:border-wine-500 dark:bg-wine-900/30 dark:text-wine-50' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
        @click="model = ''">Не важно</button>
      <button v-for="x in shown" :key="x.v" type="button" role="radio" :aria-checked="model === x.v"
        class="flex min-h-[60px] flex-col items-center justify-center rounded-2xl border-2 px-1 text-center transition active:scale-[.98]"
        :class="model === x.v ? 'border-wine-700 bg-wine-50 text-wine-800 dark:border-wine-500 dark:bg-wine-900/30 dark:text-wine-50' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
        @click="model = x.v">
        <span class="text-[11px] uppercase leading-none muted">{{ x.rel || x.wd }}</span>
        <span class="mt-1 text-base font-bold leading-none tabular-nums">{{ x.d }}</span>
        <span class="mt-0.5 text-[11px] leading-none muted">{{ x.m }}</span>
      </button>
    </div>
    <button v-if="dates.length > (required ? 8 : 7)" type="button" class="mt-2 h-11 w-full rounded-2xl text-sm font-semibold text-wine-700 dark:text-wine-200" @click="more = !more">
      {{ more ? 'Свернуть' : 'Другие даты' }}</button>
    <p v-if="!dates.length" class="rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-100">Для этого способа нет доступных дней — выберите другой.</p>
  </div>
</template>
