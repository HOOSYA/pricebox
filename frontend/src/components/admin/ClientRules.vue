<script setup lang="ts">
// Что клиент может сам сделать с заказом: окно (выкл / пока «Новый» / до начала сборки) и переключатели.
import { computed } from 'vue'

export interface Rules {
  items_add: 'off' | 'new' | 'until_pick'; items_remove: boolean; merge_open: boolean
  cancel: 'off' | 'new' | 'until_pick'; delivery: 'off' | 'new' | 'until_pick'; org_chat: 'split' | 'common'
}

const props = defineProps<{ modelValue: Rules; title: string; hint?: string; disabled?: boolean; busy?: boolean; custom?: boolean }>()
const emit = defineEmits<{ save: [Partial<Rules>]; reset: [] }>()

const WIN = [
  { v: 'off', l: 'Нет' },
  { v: 'new', l: 'Пока «Новый»' },
  { v: 'until_pick', l: 'До сборки' },
] as const
const rows = computed(() => [
  { k: 'items_add' as const, l: 'Добавлять позиции', d: 'Клиент сам дописывает товары из прайса в свой заказ.' },
  { k: 'cancel' as const, l: 'Отменять заказ', d: '' },
  { k: 'delivery' as const, l: 'Менять дату и адрес', d: '' },
])
const set = (k: keyof Rules, v: unknown) => { if (!props.disabled && props.modelValue[k] !== v) emit('save', { [k]: v } as Partial<Rules>) }
</script>

<template>
  <section class="card p-5">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <h2 class="font-semibold">{{ title }}</h2>
        <p v-if="hint" class="mt-0.5 text-sm muted">{{ hint }}</p>
      </div>
      <button v-if="custom" type="button" class="btn-ghost h-9 shrink-0 px-3 text-sm" :disabled="busy" @click="emit('reset')">Как у всех</button>
    </div>
    <p class="mt-2 text-xs muted">«Пока „Новый“» — правка сразу. «До сборки» — пока «Новый» сразу, а после принятия — запросом: вы подтверждаете одной кнопкой.
      После начала сборки — только через чат с вами.</p>

    <div class="mt-4 grid gap-4">
      <div v-for="r in rows" :key="r.k">
        <p class="text-sm font-medium">{{ r.l }}</p>
        <p v-if="r.d" class="text-xs muted">{{ r.d }}</p>
        <div class="mt-1.5 grid grid-cols-3 gap-1 rounded-2xl bg-wine-50/70 p-1 dark:bg-night-line/60" role="radiogroup">
          <button v-for="w in WIN" :key="w.v" type="button" role="radio" :aria-checked="modelValue[r.k] === w.v"
            :disabled="disabled || busy" class="h-9 rounded-xl px-1 text-[13px] font-medium transition disabled:opacity-60"
            :class="modelValue[r.k] === w.v ? 'bg-white shadow-sm text-wine-800 dark:bg-night-card dark:text-wine-100' : 'muted'"
            @click="set(r.k, w.v)">{{ w.l }}</button>
        </div>
      </div>

      <label v-for="b in [
        { k: 'items_remove' as const, l: 'Удалять и уменьшать позиции', d: 'В том же окне, что и добавление. Выключите, если уже заказываете под клиента.', off: modelValue.items_add === 'off' },
        { k: 'merge_open' as const, l: 'Предлагать дописать в открытый заказ', d: 'Если у клиента уже есть заказ на ту же дату и адрес — корзина предложит добавить туда, а не создавать второй.', off: modelValue.items_add === 'off' },
      ]" :key="b.k" class="flex items-start gap-4" :class="b.off && 'opacity-50'">
        <span class="min-w-0 flex-1">
          <span class="block text-sm font-medium">{{ b.l }}</span>
          <span class="block text-xs muted">{{ b.d }}</span>
        </span>
        <button type="button" role="switch" :aria-checked="modelValue[b.k]" :disabled="disabled || busy || b.off"
          class="relative mt-0.5 h-7 w-12 shrink-0 rounded-full transition disabled:opacity-60"
          :class="modelValue[b.k] ? 'bg-wine-700' : 'bg-stone-300 dark:bg-stone-700'" @click="set(b.k, !modelValue[b.k])">
          <span class="absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition-all" :class="modelValue[b.k] ? 'left-[22px]' : 'left-0.5'" />
        </button>
      </label>

      <div>
        <p class="text-sm font-medium">Чат нового заказа ИП</p>
        <p class="text-xs muted">Где видно переписку по заказу у клиента с несколькими адресами.</p>
        <div class="mt-1.5 grid grid-cols-2 gap-1 rounded-2xl bg-wine-50/70 p-1 dark:bg-night-line/60" role="radiogroup">
          <button v-for="w in [{ v: 'split', l: 'Отдельно по адресу' }, { v: 'common', l: 'В общем чате' }] as const" :key="w.v" type="button" role="radio"
            :aria-checked="modelValue.org_chat === w.v" :disabled="disabled || busy"
            class="h-9 rounded-xl px-1 text-[13px] font-medium transition disabled:opacity-60"
            :class="modelValue.org_chat === w.v ? 'bg-white shadow-sm text-wine-800 dark:bg-night-card dark:text-wine-100' : 'muted'"
            @click="set('org_chat', w.v)">{{ w.l }}</button>
        </div>
      </div>
    </div>
  </section>
</template>
