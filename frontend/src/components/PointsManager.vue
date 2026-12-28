<script setup lang="ts">
// Точки клиента (магазины): адрес, кто принимает. В профиле клиента и в карточке клиента у менеджера.
import { onMounted, reactive, ref } from 'vue'
import { api } from '@/api/client'
import type { CustomerPoint } from '@/api/types'
import Icon from './Icon.vue'
import BottomSheet from './BottomSheet.vue'

const props = withDefaults(defineProps<{ base: string; staff?: boolean; title?: string; hint?: string; bare?: boolean
  /** Только просмотр: человек на адресе ИП (адреса меняет владелец) */
  readonly?: boolean }>(),
  { staff: false, title: 'Мои адреса', hint: 'Магазины и точки, куда возить заказы. Выбираются при оформлении.' })
const emit = defineEmits<{ changed: [points: CustomerPoint[]] }>()
const points = ref<CustomerPoint[]>([])
const loaded = ref(false)
const open = ref(false)
const editId = ref<number | null>(null)
const form = reactive({ title: '', address: '', contact_name: '', contact_phone: '', note: '' })
const busy = ref(false)
const err = ref('')
const call = <T,>(path: string, opts: Parameters<typeof api>[1] = {}) => api<T>(props.base + path, { ...opts, staff: props.staff })

async function load() {
  try { points.value = (await call<{ items: CustomerPoint[] }>('')).items; emit('changed', points.value) } catch { /* не критично */ }
  loaded.value = true
}
onMounted(load)
defineExpose({ load })

function edit(p: CustomerPoint | null) {
  if (props.readonly) return
  editId.value = p?.id ?? null; err.value = ''
  Object.assign(form, { title: p?.title ?? '', address: p?.address ?? '', contact_name: p?.contact_name ?? '', contact_phone: p?.contact_phone ?? '', note: p?.note ?? '' })
  open.value = true
}
async function save() {
  if (form.address.trim().length < 3) { err.value = 'Укажите адрес'; return }
  busy.value = true; err.value = ''
  try {
    await call(editId.value ? `/${editId.value}` : '', { method: editId.value ? 'PUT' : 'POST', body: { ...form } })
    open.value = false
    await load()
  } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
async function remove() {
  if (!editId.value || !confirm('Удалить адрес? В уже оформленных заказах он останется.')) return
  busy.value = true
  try { await call(`/${editId.value}`, { method: 'DELETE' }); open.value = false; await load() } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <section :class="bare ? '' : 'card p-5'">
    <div class="flex items-center justify-between gap-2">
      <p class="text-sm font-semibold">{{ title }}<span v-if="points.length" class="ml-1 font-normal muted">· {{ points.length }}</span></p>
      <button v-if="!readonly" type="button" class="flex h-9 items-center gap-1 rounded-full px-3 text-sm font-semibold text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line" @click="edit(null)">
        <Icon name="plus" :size="18" />Добавить</button>
    </div>
    <p v-if="loaded && !points.length" class="mt-1 text-xs muted">{{ hint }}</p>
    <ul v-if="points.length" class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="p in points" :key="p.id">
        <button type="button" class="flex w-full items-start gap-3 py-3 text-left" @click="edit(p)">
          <Icon name="pin" :size="20" class="mt-0.5 shrink-0 text-wine-600 dark:text-wine-300" />
          <span class="min-w-0 flex-1">
            <span v-if="p.title" class="block text-sm font-semibold">{{ p.title }}</span>
            <span class="block text-sm" :class="p.title ? 'muted' : 'font-medium'">{{ p.address }}</span>
            <span v-if="p.contact_name || p.contact_phone" class="mt-0.5 block text-xs muted">Принимает: {{ [p.contact_name, p.contact_phone].filter(Boolean).join(' · ') }}</span>
            <span v-if="p.note" class="mt-0.5 block text-xs muted">{{ p.note }}</span>
          </span>
          <Icon v-if="!readonly" name="edit" :size="18" class="mt-0.5 shrink-0 muted" />
        </button>
      </li>
    </ul>

    <BottomSheet :open="open" :title="editId ? 'Адрес' : 'Новый адрес'" @close="open = false">
      <form class="space-y-3 p-4" @submit.prevent="save">
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Адрес *</span>
          <textarea v-model="form.address" class="input h-20 resize-none py-3" maxlength="1000" placeholder="Город, улица, дом, вход / этаж" autocomplete="street-address" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Название точки</span>
          <input v-model="form.title" class="input" maxlength="200" placeholder="Например: магазин на Ленина" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Кто принимает (закупщик)</span>
          <input v-model="form.contact_name" class="input" maxlength="200" placeholder="Имя" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Телефон на точке</span>
          <input v-model="form.contact_phone" class="input" type="tel" inputmode="tel" maxlength="32" placeholder="+7 900 000-00-00" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Примечание</span>
          <input v-model="form.note" class="input" maxlength="1000" placeholder="Часы приёма, въезд, ориентир" /></label>
        <p v-if="err" class="text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>
        <button class="btn-primary h-12 w-full" :disabled="busy">Сохранить</button>
        <button v-if="editId" type="button" class="btn-ghost h-12 w-full text-wine-700 dark:text-wine-300" :disabled="busy" @click="remove">
          <Icon name="trash" :size="18" />Удалить адрес</button>
      </form>
    </BottomSheet>
  </section>
</template>
