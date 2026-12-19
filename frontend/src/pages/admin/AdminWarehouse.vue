<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { plural } from '@/api/format'
import Icon from '@/components/Icon.vue'
import { deliveryIcon, deliveryPlace } from '@/composables/delivery'
import type { Delivery } from '@/api/types'
import { useLive } from '@/composables/live'
import { useRouter } from 'vue-router'

interface WallOrder {
  id: number; number: number; status: string; kind: string; shop: string
  manager: { id: number | null; name: string | null }
  wh_state: 'picking' | 'picked' | null; wh_by: string | null; wh_by_id: number | null; wh_done_at: string | null; created_at: string
  progress: { total: number; done: number; marks: number }
  delivery: Delivery | null
}
const data = ref<{ items: WallOrder[]; managers: { id: number | null; name: string }[]; me: number } | null>(null)
const error = ref('')
type Tab = 'todo' | 'picking' | 'picked'
const tab = ref<Tab>((localStorage.getItem('wh-tab') as Tab) || 'todo')
watch(tab, (v) => localStorage.setItem('wh-tab', v))
const only = ref<string>('')  // '' — все менеджеры, иначе id (или 'none')

// Избранные менеджеры — на этом телефоне; их заказы всегда сверху
const fav = ref<Set<string>>(new Set(JSON.parse(localStorage.getItem('wh-fav') || '[]')))
function toggleFav(id: number | null) {
  const k = String(id ?? 'none'); const s = new Set(fav.value)
  if (s.has(k)) s.delete(k); else s.add(k)
  fav.value = s; localStorage.setItem('wh-fav', JSON.stringify([...s]))
}
const isFav = (id: number | null) => fav.value.has(String(id ?? 'none'))

let known = new Set<number>()
const router = useRouter()
const starting = ref<number | null>(null)
async function startPick(id: number) {
  starting.value = id
  try { await adminApi(`/admin/warehouse/${id}/start`, { method: 'POST', body: { force: false } }); navigator.vibrate?.(30) } catch { /* откроем — там видно, кто собирает */ }
  starting.value = null
  router.push(`/admin/warehouse/${id}`)
}

async function load() {
  try {
    const d = await adminApi<NonNullable<typeof data.value>>('/admin/warehouse')
    // новый заказ на сборку — короткая вибрация
    const fresh = d.items.filter((o) => !o.wh_state && !known.has(o.id))
    if (data.value && fresh.length) navigator.vibrate?.(120)
    known = new Set(d.items.map((o) => o.id))
    data.value = d; error.value = ''
  } catch (e) { if (!data.value) error.value = (e as Error).message }
}
onMounted(load)
let lt = 0
useLive('/admin/events', true, () => { clearTimeout(lt); lt = window.setTimeout(load, 700) })

const stateOf = (o: WallOrder): Tab => (o.wh_state === 'picked' || o.status === 'assembled' ? 'picked' : o.wh_state === 'picking' ? 'picking' : 'todo')
const counts = computed(() => {
  const c = { todo: 0, picking: 0, picked: 0 }
  for (const o of data.value?.items ?? []) c[stateOf(o)]++
  return c
})
const TABS: { k: Tab; l: string }[] = [{ k: 'todo', l: 'К сборке' }, { k: 'picking', l: 'Собираю' }, { k: 'picked', l: 'Собран' }]

// Группы по менеджеру: избранные — первыми, внутри — по номеру заказа
const groups = computed(() => {
  const rows = (data.value?.items ?? []).filter((o) => stateOf(o) === tab.value && (!only.value || String(o.manager.id ?? 'none') === only.value))
  const by = new Map<string, { id: number | null; name: string; items: WallOrder[] }>()
  for (const o of rows) {
    const k = String(o.manager.id ?? 'none')
    if (!by.has(k)) by.set(k, { id: o.manager.id, name: o.manager.name || 'Без менеджера', items: [] })
    by.get(k)!.items.push(o)
  }
  return [...by.values()].sort((a, b) => Number(isFav(b.id)) - Number(isFav(a.id)) || a.name.localeCompare(b.name, 'ru'))
})
const pct = (o: WallOrder) => Math.round((o.progress.done / Math.max(1, o.progress.total)) * 100)
const time = (iso: string) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
</script>

<template>
  <div class="flex items-baseline justify-between gap-3">
    <h1 class="h-serif text-3xl">Склад</h1>
    <p v-if="data" class="text-sm muted">{{ counts.todo }} {{ plural(counts.todo, 'заказ', 'заказа', 'заказов') }} ждут сборки</p>
  </div>
  <p v-if="error" class="card mt-4 p-5 text-sm">{{ error }}</p>

  <div class="seg mt-4" role="tablist">
    <button v-for="t in TABS" :key="t.k" type="button" role="tab" class="seg-item" :class="{ 'seg-on': tab === t.k }" :aria-selected="tab === t.k" @click="tab = t.k">
      {{ t.l }}<span class="ml-1 tabular-nums opacity-60">{{ counts[t.k] }}</span>
    </button>
  </div>

  <!-- Менеджеры: фильтр и избранные (звёздочка) -->
  <div v-if="data && data.managers.length > 1" class="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:px-0">
    <button class="chip h-9 shrink-0" :class="!only ? 'chip-active' : ''" @click="only = ''">Все</button>
    <span v-for="m in data.managers" :key="String(m.id)" class="chip h-9 shrink-0 gap-1 !pr-1" :class="only === String(m.id ?? 'none') ? 'chip-active' : ''">
      <button class="pl-1" @click="only = only === String(m.id ?? 'none') ? '' : String(m.id ?? 'none')">{{ m.name }}</button>
      <button class="grid h-7 w-7 place-items-center rounded-full" :aria-label="isFav(m.id) ? 'Убрать из избранных' : 'В избранные'" @click="toggleFav(m.id)">
        <Icon name="star" :size="15" :class="isFav(m.id) ? 'fill-amber-400 text-amber-500' : 'opacity-40'" />
      </button>
    </span>
  </div>

  <div v-if="data && !groups.length" class="card mt-5 grid place-items-center p-10 text-center">
    <Icon name="box" :size="32" class="text-wine-300" />
    <p class="mt-3 font-semibold">{{ tab === 'todo' ? 'Заказов на сборку нет' : tab === 'picking' ? 'Сейчас ничего не собирается' : 'Собранных заказов нет' }}</p>
    <p class="mt-1 text-sm muted">Заказ появится здесь, как только менеджер его примет</p>
  </div>

  <section v-for="g in groups" :key="String(g.id)" class="mt-5">
    <p class="flex items-center gap-1.5 px-1 text-sm font-semibold muted">
      <Icon v-if="isFav(g.id)" name="star" :size="14" class="fill-amber-400 text-amber-500" />{{ g.name }} · {{ g.items.length }}
    </p>
    <div class="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
      <RouterLink v-for="o in g.items" :key="o.id" :to="`/admin/warehouse/${o.id}`" class="card block min-w-0 p-4 transition active:scale-[.99]">
        <div class="flex items-start gap-3">
          <div class="min-w-0 flex-1">
            <p class="text-lg font-bold leading-tight">№{{ o.number }}
              <span v-if="o.kind === 'preorder'" class="ml-1 rounded-full bg-sky-100 px-2 py-0.5 align-middle text-[11px] font-bold text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">предзаказ</span>
            </p>
            <p class="truncate text-sm">{{ o.shop }}</p>
            <p v-if="o.delivery" class="mt-0.5 flex items-center gap-1 text-xs muted"><Icon :name="deliveryIcon(o.delivery.type)" :size="14" class="shrink-0" />
              <span class="truncate"><b class="font-semibold">{{ o.delivery.type_label }}</b><template v-if="deliveryPlace(o.delivery)"> · {{ deliveryPlace(o.delivery) }}</template></span></p>
          </div>
          <span v-if="o.status === 'assembled'" class="shrink-0 rounded-full bg-emerald-100 px-2.5 py-1 text-[11px] font-semibold text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200">подтверждён</span>
          <span v-else-if="o.wh_state === 'picked'" class="shrink-0 rounded-full bg-amber-100 px-2.5 py-1 text-[11px] font-semibold text-amber-900 dark:bg-amber-900/40 dark:text-amber-100">ждёт менеджера</span>
          <span v-else-if="o.wh_state === 'picking'" class="shrink-0 rounded-full bg-wine-50 px-2.5 py-1 text-[11px] font-semibold text-wine-800 dark:bg-night-line dark:text-wine-100">{{ o.wh_by_id === data?.me ? 'собираю' : o.wh_by }}</span>
        </div>
        <div class="mt-3 h-2 overflow-hidden rounded-full bg-wine-50 dark:bg-night-line">
          <div class="h-full rounded-full transition-all" :class="o.progress.done === o.progress.total ? 'bg-emerald-500' : 'bg-wine-600'" :style="{ width: pct(o) + '%' }" />
        </div>
        <p class="mt-2 flex flex-wrap gap-x-3 text-xs muted">
          <span class="tabular-nums">{{ o.progress.done }} из {{ o.progress.total }} {{ plural(o.progress.total, 'позиции', 'позиций', 'позиций') }}</span>
          <span v-if="o.progress.marks" class="font-semibold text-amber-700 dark:text-amber-300">отметок: {{ o.progress.marks }}</span>
          <span>заказ {{ time(o.created_at) }}</span>
        </p>
        <button v-if="!o.wh_state && o.status !== 'assembled'" type="button" class="btn-primary mt-3 h-11 w-full text-sm" :disabled="starting === o.id"
          @click.prevent.stop="startPick(o.id)"><Icon name="box" :size="18" />{{ starting === o.id ? 'Открываем…' : 'Начать сборку' }}</button>
      </RouterLink>
    </div>
  </section>
</template>
