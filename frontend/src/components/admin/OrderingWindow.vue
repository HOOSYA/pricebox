<script setup lang="ts">
import { reactive, watch } from 'vue'

export interface Window { closed: boolean; message: string; schedule: boolean; days: number[]; from: string; until: string; describe?: string }

const props = defineProps<{ modelValue: Window; title: string; hint: string; disabled?: boolean; busy?: boolean; state?: { open: boolean; message: string } | null }>()
const emit = defineEmits<{ save: [Window] }>()
const DAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const w = reactive<Window>({ ...props.modelValue, days: [...props.modelValue.days] })
watch(() => props.modelValue, (v) => Object.assign(w, { ...v, days: [...v.days] }))
const toggleDay = (d: number) => { w.days = w.days.includes(d) ? w.days.filter((x) => x !== d) : [...w.days, d].sort() }
const save = () => emit('save', { closed: w.closed, message: w.message, schedule: w.schedule, days: w.days, from: w.from, until: w.until })
</script>

<template>
  <section class="card p-5 sm:p-6">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div class="min-w-0">
        <h2 class="text-lg font-semibold">{{ title }}</h2>
        <p class="mt-0.5 text-sm muted">{{ hint }}</p>
      </div>
      <span v-if="state" class="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
        :class="state.open ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : 'bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300'">
        <span class="h-2 w-2 rounded-full" :class="state.open ? 'bg-emerald-500' : 'bg-red-500'" />{{ state.open ? 'Сейчас открыт' : 'Сейчас закрыт' }}
      </span>
    </div>

    <fieldset :disabled="disabled" class="mt-4 space-y-4">
      <label class="flex items-center justify-between gap-4 rounded-2xl border border-wine-100 p-4 dark:border-night-line">
        <span><b class="text-sm">Закрыть приём сейчас</b><span class="block text-xs muted">Кнопка «Оформить заказ» станет недоступна, клиенты увидят ваш текст</span></span>
        <input v-model="w.closed" type="checkbox" class="h-5 w-5 shrink-0 accent-wine-700" />
      </label>

      <label class="flex items-center justify-between gap-4 rounded-2xl border border-wine-100 p-4 dark:border-night-line">
        <span><b class="text-sm">Принимать по расписанию</b><span class="block text-xs muted">Заказы только в выбранные дни и часы (время московское)</span></span>
        <input v-model="w.schedule" type="checkbox" class="h-5 w-5 shrink-0 accent-wine-700" />
      </label>
      <div v-if="w.schedule" class="rounded-2xl bg-wine-50/60 p-4 dark:bg-night-line">
        <div class="flex flex-wrap gap-1.5">
          <button v-for="(d, i) in DAYS" :key="i" type="button" class="chip h-9 w-11 justify-center" :class="w.days.includes(i) ? 'chip-active' : ''" @click="toggleDay(i)">{{ d }}</button>
        </div>
        <div class="mt-3 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-2 sm:max-w-xs">
          <label class="date-field"><span>с</span><input v-model="w.from" type="time" /></label>
          <label class="date-field"><span>до</span><input v-model="w.until" type="time" /></label>
        </div>
      </div>

      <label class="block"><span class="mb-1 block text-xs font-medium muted">Текст для клиентов, когда приём закрыт</span>
        <textarea v-model="w.message" rows="2" maxlength="500" class="input py-2" placeholder="Например: заказы на пятничную поставку — до четверга 14:00" /></label>

      <button v-if="!disabled" class="btn-primary h-11" :disabled="busy" @click.prevent="save">Сохранить</button>
    </fieldset>
    <p v-if="disabled" class="mt-3 text-xs muted">Меняет старший менеджер.</p>
  </section>
</template>
