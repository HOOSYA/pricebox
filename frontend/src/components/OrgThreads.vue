<script setup lang="ts">
// Навигация внутри чатов ИП: «Общий чат» + ветки заказов (номер, адрес, статус, непрочитанные).
// Фильтр по адресу; ветки завершённых заказов свёрнуты в «Архив». У выбранной ветки — переключатель
// «показывать в общем чате» (если можно менять).
import { computed, ref } from 'vue'
import { ORDER_STATUS, type OrgChats, type OrgThread } from '@/api/types'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ org: OrgChats; modelValue: number; canToggle?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [v: number]; toggle: [t: OrgThread, on: boolean]; open: [id: number] }>()
const point = ref<number | 0>(0)
const showArchive = ref(false)
const points = computed(() => {
  const m = new Map<number, string>()
  for (const t of props.org.threads) if (t.point) m.set(t.point.id, t.point.title || t.point.address)
  return [...m.entries()]
})
const filtered = computed(() => props.org.threads.filter((t) => !point.value || t.point?.id === point.value))
const live = computed(() => filtered.value.filter((t) => !t.archived || t.id === props.modelValue))
const archived = computed(() => filtered.value.filter((t) => t.archived && t.id !== props.modelValue))
const archivedUnread = computed(() => archived.value.reduce((s, t) => s + t.unread, 0))
const current = computed(() => props.org.threads.find((t) => t.id === props.modelValue) ?? null)
const toggleAllowed = computed(() => !!current.value && (props.canToggle || !!current.value.can_toggle))
const pick = (id: number) => emit('update:modelValue', id)
</script>

<template>
  <div class="shrink-0 border-b border-wine-100 bg-white/60 px-3 py-2 dark:border-night-line dark:bg-night-card/60 sm:px-5">
    <div class="flex items-center gap-2">
      <Icon name="list" :size="14" class="shrink-0 muted" />
      <p class="min-w-0 flex-1 truncate text-xs font-semibold">{{ org.name }}</p>
      <select v-if="points.length > 1" v-model.number="point" class="input h-8 w-auto max-w-[45%] py-0 text-xs" aria-label="Адрес">
        <option :value="0">Все адреса</option>
        <option v-for="[id, title] in points" :key="id" :value="id">{{ title }}</option>
      </select>
    </div>
    <div class="no-scrollbar -mx-1 mt-2 flex items-center gap-1.5 overflow-x-auto px-1">
      <button type="button" class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-xs font-semibold transition"
        :class="modelValue === 0 ? 'border-wine-700 bg-wine-700 text-white dark:border-wine-500 dark:bg-wine-600' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
        @click="pick(0)">
        <Icon name="chat" :size="13" />Общий чат
        <span v-if="org.common.unread && modelValue !== 0" class="rounded-full bg-wine-700 px-1.5 text-[10px] text-white">{{ org.common.unread }}</span>
      </button>
      <button v-for="t in live" :key="t.id" type="button" class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-xs font-semibold transition"
        :class="modelValue === t.id ? 'border-wine-700 bg-wine-700 text-white dark:border-wine-500 dark:bg-wine-600' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
        :title="[t.point?.title || t.point?.address, t.person, ORDER_STATUS[t.status]?.label].filter(Boolean).join(' · ')" @click="pick(t.id)">
        №{{ t.number }}
        <span class="max-w-[9rem] truncate font-normal opacity-75">{{ t.point?.title || t.point?.address || ORDER_STATUS[t.status]?.label }}</span>
        <span v-if="t.unread && modelValue !== t.id" class="rounded-full bg-wine-700 px-1.5 text-[10px] text-white">{{ t.unread }}</span>
      </button>
      <button v-if="archived.length" type="button" class="inline-flex h-8 shrink-0 items-center gap-1 rounded-full px-3 text-xs muted hover:bg-wine-50 dark:hover:bg-night-line" @click="showArchive = !showArchive">
        Архив {{ archived.length }}<span v-if="archivedUnread" class="rounded-full bg-wine-700 px-1.5 text-[10px] text-white">{{ archivedUnread }}</span>
        <Icon name="chevron" :size="12" :class="showArchive ? '-rotate-90' : 'rotate-90'" />
      </button>
    </div>
    <div v-if="showArchive && archived.length" class="no-scrollbar -mx-1 mt-1.5 flex gap-1.5 overflow-x-auto px-1">
      <button v-for="t in archived" :key="t.id" type="button" class="inline-flex h-7 shrink-0 items-center gap-1 rounded-full border border-dashed border-wine-100 px-2.5 text-[11px] dark:border-night-line"
        @click="pick(t.id)">№{{ t.number }} · {{ ORDER_STATUS[t.status]?.label }}<span v-if="t.unread" class="rounded-full bg-wine-700 px-1 text-[10px] text-white">{{ t.unread }}</span></button>
    </div>
    <div v-if="current" class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      <button type="button" class="font-semibold text-wine-700 hover:underline dark:text-wine-200" @click="emit('open', current.id)">Заказ №{{ current.number }}</button>
      <span class="muted">{{ [current.point?.title || current.point?.address, current.person, ORDER_STATUS[current.status]?.label].filter(Boolean).join(' · ') }}</span>
      <label v-if="toggleAllowed" class="ml-auto inline-flex cursor-pointer items-center gap-1.5">
        <input type="checkbox" :checked="current.in_common" class="h-4 w-4 accent-wine-700" @change="emit('toggle', current, ($event.target as HTMLInputElement).checked)" />
        Показывать в общем чате
      </label>
      <span v-else-if="current.in_common" class="ml-auto muted">Видна в общем чате</span>
    </div>
  </div>
</template>
