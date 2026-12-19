<script setup lang="ts">
// Быстрые ответы менеджера: общие шаблоны магазина (правит старший) и свои. Нажали — текст в поле ввода.
// {имя} — имя клиента, {менеджер} — имя сотрудника.
import { computed, reactive, ref } from 'vue'
import { adminApi, staffMe } from '@/api/admin'
import BottomSheet from '@/components/BottomSheet.vue'
import Icon from '@/components/Icon.vue'

interface Reply { title: string; text: string }
interface Data { shared: Reply[]; mine: Reply[]; can_edit_shared: boolean }

// bare — без своей кнопки (открывают снаружи через show(), например из меню «+» у поля ввода)
// inline — список встроенной панелью прямо над полем ввода (не шторкой поверх экрана: шторку на телефоне
// с открытой клавиатурой бывает не видно). Шторка остаётся только для настройки шаблонов.
const props = defineProps<{ clientName?: string | null; bare?: boolean; inline?: boolean }>()
const emit = defineEmits<{ pick: [text: string] }>()
const open = ref(false)
const panel = ref(false)
const data = ref<Data | null>(null)
const me = ref('')
const error = ref('')
const busy = ref(false)
const edit = reactive<{ scope: 'mine' | 'shared' | null; items: Reply[] }>({ scope: null, items: [] })

async function show() {
  if (props.inline) panel.value = !panel.value
  else open.value = true
  error.value = ''
  edit.scope = null
  if (props.inline && !panel.value) return
  try {
    data.value = await adminApi<Data>('/admin/quick-replies')
    staffMe().then((m) => (me.value = m?.name ?? '')).catch(() => {})
  } catch (e) { error.value = (e as Error).message }
}
function fill(t: string) {
  const name = (props.clientName ?? '').trim().split(/\s+/)[0] || ''
  let s = name ? t.replace(/\{имя\}/g, name) : t.replace(/\{имя\},?\s*/g, '')
  s = s.replace(/\{менеджер\}/g, me.value || 'Менеджер')
  return s.charAt(0).toUpperCase() + s.slice(1)
}
function pick(r: Reply) { emit('pick', fill(r.text)); open.value = false; panel.value = false }
function settings() {
  (document.activeElement as HTMLElement | null)?.blur?.()
  panel.value = false
  open.value = true
}
const all = computed(() => [...(data.value?.mine ?? []), ...(data.value?.shared ?? [])])
function startEdit(scope: 'mine' | 'shared') {
  edit.scope = scope
  edit.items = (scope === 'mine' ? data.value!.mine : data.value!.shared).map((x) => ({ ...x }))
  if (!edit.items.length) edit.items.push({ title: '', text: '' })
}
async function save() {
  busy.value = true; error.value = ''
  try {
    data.value = await adminApi<Data>('/admin/quick-replies', { method: 'PUT', body: {
      scope: edit.scope, items: edit.items.filter((x) => x.title.trim() && x.text.trim()).map((x) => ({ title: x.title.trim(), text: x.text.trim() })) } })
    edit.scope = null
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const groups = computed(() => [
  { key: 'mine' as const, title: 'Мои', items: data.value?.mine ?? [], editable: true },
  { key: 'shared' as const, title: 'Общие', items: data.value?.shared ?? [], editable: !!data.value?.can_edit_shared },
])
defineExpose({ show, close: () => (panel.value = false) })
</script>

<template>
  <button v-if="!bare" type="button" class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-800 transition hover:bg-wine-100 dark:bg-night-line dark:text-wine-100"
    aria-label="Быстрые ответы" title="Быстрые ответы" @mousedown.prevent @click="show"><Icon name="bolt" :size="20" /></button>

  <div v-if="inline && panel" class="mb-2 rounded-2xl bg-white p-1.5 shadow-lift ring-1 ring-wine-100 dark:bg-night-card dark:ring-night-line">
    <div class="flex items-center gap-1 px-2 pb-1">
      <p class="flex-1 text-xs font-semibold uppercase tracking-wide muted">Быстрые ответы</p>
      <button type="button" class="h-8 rounded-lg px-2 text-sm font-semibold text-wine-700 dark:text-wine-300" @mousedown.prevent @click="settings">Настроить</button>
      <button type="button" class="grid h-8 w-8 place-items-center rounded-lg muted" aria-label="Закрыть" @mousedown.prevent @click="panel = false"><Icon name="x" :size="18" /></button>
    </div>
    <p v-if="error" class="px-2 pb-2 text-sm text-red-600">{{ error }}</p>
    <div v-else-if="!data" class="px-2 pb-2 text-sm muted">Загружаем…</div>
    <ul v-else-if="all.length" class="max-h-[min(36vh,260px)] space-y-1 overflow-y-auto overscroll-contain">
      <li v-for="(r, i) in all" :key="i">
        <button type="button" class="w-full rounded-xl px-3 py-2 text-left transition hover:bg-wine-50 active:bg-wine-50 dark:hover:bg-night-line dark:active:bg-night-line"
          @mousedown.prevent @click="pick(r)">
          <span class="block text-sm font-semibold">{{ r.title }}</span>
          <span class="block truncate text-sm muted">{{ fill(r.text) }}</span>
        </button>
      </li>
    </ul>
    <div v-else class="px-2 pb-2 text-sm muted">Шаблонов пока нет. <button type="button" class="font-semibold text-wine-700 dark:text-wine-300" @mousedown.prevent @click="settings">Добавить</button></div>
  </div>

  <BottomSheet :open="open" title="Быстрые ответы" @close="open = false">
    <p v-if="error" class="mb-3 text-sm text-red-600">{{ error }}</p>
    <template v-if="!edit.scope">
      <section v-for="g in groups" :key="g.key" class="mb-5 last:mb-0">
        <div class="mb-2 flex items-center justify-between">
          <p class="text-xs font-semibold uppercase tracking-wide muted">{{ g.title }}</p>
          <button v-if="g.editable" type="button" class="text-sm font-semibold text-wine-700 dark:text-wine-300" @click="startEdit(g.key)">{{ g.items.length ? 'Изменить' : 'Добавить' }}</button>
        </div>
        <ul v-if="g.items.length" class="space-y-2">
          <li v-for="(r, i) in g.items" :key="i">
            <button type="button" class="w-full rounded-2xl bg-wine-50/70 px-4 py-3 text-left transition active:scale-[.99] dark:bg-night-line/70" @click="pick(r)">
              <span class="block text-sm font-semibold">{{ r.title }}</span>
              <span class="mt-0.5 line-clamp-2 block text-sm muted">{{ fill(r.text) }}</span>
            </button>
          </li>
        </ul>
        <p v-else class="text-sm muted">{{ g.key === 'mine' ? 'Сохраните фразы, которые пишете чаще всего.' : 'Пока нет.' }}</p>
      </section>
      <p class="mt-4 text-xs muted">В тексте можно писать {имя} — подставится имя клиента.</p>
    </template>

    <form v-else class="space-y-3" @submit.prevent="save">
      <p class="text-sm font-semibold">{{ edit.scope === 'mine' ? 'Мои шаблоны' : 'Общие шаблоны — видят все менеджеры' }}</p>
      <div v-for="(r, i) in edit.items" :key="i" class="rounded-2xl bg-wine-50/60 p-3 dark:bg-night-line/60">
        <div class="flex gap-2">
          <input v-model="r.title" class="input h-10 text-sm" maxlength="60" placeholder="Название: «Реквизиты»" />
          <button type="button" class="grid h-10 w-10 shrink-0 place-items-center rounded-xl muted hover:bg-white dark:hover:bg-night-card" aria-label="Удалить" @click="edit.items.splice(i, 1)"><Icon name="trash" :size="16" /></button>
        </div>
        <textarea v-model="r.text" class="input mt-2 h-20 resize-none py-2 text-sm" maxlength="2000" placeholder="{имя}, ваш заказ собран…" />
      </div>
      <button v-if="edit.items.length < 40" type="button" class="btn-ghost h-10 w-full text-sm" @click="edit.items.push({ title: '', text: '' })"><Icon name="plus" :size="16" />Ещё шаблон</button>
      <div class="flex gap-2 pt-1">
        <button type="button" class="btn-ghost h-11 flex-1" @click="edit.scope = null">Отмена</button>
        <button class="btn-primary h-11 flex-1" :disabled="busy">{{ busy ? 'Сохраняем…' : 'Сохранить' }}</button>
      </div>
    </form>
  </BottomSheet>
</template>
