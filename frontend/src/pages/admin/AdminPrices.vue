<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { adminApi, STATUS_LABEL, type PriceVersion } from '@/api/admin'
import { dateTime } from '@/api/format'
import Icon from '@/components/Icon.vue'

const router = useRouter()
const data = ref<{ current_id: number | null; active_products: number; settings: Record<string, number>; items: PriceVersion[] } | null>(null)
const busy = ref(false)
const error = ref('')
const drag = ref(false)
const th = reactive({ match_auto_threshold: 95, match_review_threshold: 80 })
const thMsg = ref('')

async function load() {
  data.value = await adminApi('/admin/prices')
  Object.assign(th, data.value!.settings)
}
onMounted(load)
const current = computed(() => data.value?.items.find((v) => v.is_current) ?? null)

async function upload(f: File | undefined) {
  if (!f) return
  error.value = ''
  if (!/\.(xlsx?|csv)$/i.test(f.name)) { error.value = 'Нужен файл .xls, .xlsx или .csv'; return }
  busy.value = true
  try {
    const fd = new FormData()
    fd.append('file', f)
    const v = await adminApi<PriceVersion>('/admin/prices/upload', { method: 'POST', body: fd })
    router.push(`/admin/prices/${v.id}`)
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
function onDrop(e: DragEvent) { drag.value = false; upload(e.dataTransfer?.files[0]) }
async function saveTh() {
  thMsg.value = ''
  try { await adminApi('/admin/prices/settings/matching', { method: 'PUT', body: { ...th } }); thMsg.value = 'Сохранено' } catch (e) { thMsg.value = (e as Error).message }
}
const statusClass = (s: string) => ({
  published: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300',
  review: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300',
  mapping: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300',
  failed: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300',
}[s] ?? 'bg-wine-50 text-ink-soft dark:bg-night-line dark:text-wine-200')
</script>

<template>
  <h1 class="h-serif text-3xl">Актуальный прайс</h1>

  <section class="mt-6 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
    <div class="card p-5">
      <template v-if="current">
        <p class="text-sm muted">Опубликован {{ dateTime(current.published_at) }}<template v-if="current.uploaded_by"> · {{ current.uploaded_by }}</template></p>
        <p class="mt-1 text-lg font-semibold">{{ current.file_name }}</p>
        <dl class="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
          <div><dt class="muted">Позиций</dt><dd class="text-xl font-bold tabular-nums">{{ current.stats.published_items ?? current.stats.total }}</dd></div>
          <div><dt class="muted">Обновлено</dt><dd class="text-xl font-bold tabular-nums">{{ current.stats.updated ?? 0 }}</dd></div>
          <div><dt class="muted">Новых</dt><dd class="text-xl font-bold tabular-nums">{{ current.stats.new ?? 0 }}</dd></div>
          <div><dt class="muted">Скрыто</dt><dd class="text-xl font-bold tabular-nums">{{ current.stats.hidden ?? 0 }}</dd></div>
          <div><dt class="muted">Изменились цены</dt><dd class="text-xl font-bold tabular-nums">{{ current.stats.price_changed ?? 0 }}</dd></div>
          <div><dt class="muted">Ошибки в строках</dt><dd class="text-xl font-bold tabular-nums">{{ current.stats.errors ?? 0 }}</dd></div>
        </dl>
        <p class="mt-4 text-sm muted">Дата в шапке файла: {{ current.price_date ?? '—' }} · активных товаров: {{ data?.active_products }}</p>
      </template>
      <p v-else class="muted">Прайс ещё не публиковался — загрузите первый файл.</p>
    </div>

    <label class="card flex cursor-pointer flex-col items-center justify-center gap-3 border-2 border-dashed p-8 text-center transition"
      :class="drag ? 'border-wine-500 bg-wine-50 dark:bg-night-line' : 'border-wine-200 dark:border-night-line'"
      @dragover.prevent="drag = true" @dragleave="drag = false" @drop.prevent="onDrop">
      <Icon name="box" :size="36" class="text-wine-500" />
      <span class="font-semibold">{{ busy ? 'Загружаем…' : 'Загрузить новый прайс' }}</span>
      <span class="text-sm muted">XLS, XLSX или CSV<span class="max-lg:hidden"> — перетащите файл или нажмите</span><span class="lg:hidden"> — нажмите, чтобы выбрать файл</span>. Каталог не изменится до вашего подтверждения.</span>
      <input type="file" accept=".xls,.xlsx,.csv" class="hidden" :disabled="busy" @change="upload(($event.target as HTMLInputElement).files?.[0])" />
      <p v-if="error" class="text-sm text-red-600 dark:text-red-400">{{ error }}</p>
    </label>
  </section>

  <section class="card mt-6 overflow-hidden">
    <h2 class="px-6 pt-5 text-lg font-semibold">История загрузок</h2>
    <div class="overflow-x-auto">
      <ul class="mt-2 divide-y divide-wine-50 sm:hidden dark:divide-night-line">
        <li v-for="v in data?.items" :key="v.id">
          <RouterLink :to="`/admin/prices/${v.id}`" class="flex items-center gap-3 px-6 py-3 active:bg-wine-50 dark:active:bg-night-line">
            <span class="min-w-0 flex-1">
              <span class="block truncate text-sm font-medium">{{ v.file_name }}<span v-if="v.is_current" class="ml-1 text-xs text-wine-600">● текущий</span></span>
              <span class="block text-xs muted">{{ dateTime(v.uploaded_at) }} · {{ v.stats.total ?? '—' }} поз. · новых {{ v.stats.new ?? 0 }} · скрыто {{ v.stats.hidden ?? 0 }}</span>
            </span>
            <span class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="statusClass(v.status)">{{ STATUS_LABEL[v.status] }}</span>
          </RouterLink>
        </li>
      </ul>
      <table class="mt-3 hidden w-full text-sm sm:table">
        <thead class="text-left text-xs uppercase tracking-wide muted"><tr>
          <th class="px-6 py-2">Файл</th><th class="px-3 py-2">Загружен</th><th class="px-3 py-2">Статус</th>
          <th class="px-3 py-2 text-right">Позиций</th><th class="px-3 py-2 text-right">Новых</th><th class="px-3 py-2 text-right">Скрыто</th><th class="px-6 py-2" />
        </tr></thead>
        <tbody>
          <tr v-for="v in data?.items" :key="v.id" class="border-t border-wine-50 dark:border-night-line">
            <td class="px-6 py-3 font-medium">{{ v.file_name }} <span v-if="v.is_current" class="ml-1 text-xs text-wine-600">● текущий</span></td>
            <td class="px-3 py-3 muted">{{ dateTime(v.uploaded_at) }}</td>
            <td class="px-3 py-3"><span class="rounded-full px-2.5 py-1 text-xs font-semibold" :class="statusClass(v.status)">{{ STATUS_LABEL[v.status] }}</span></td>
            <td class="px-3 py-3 text-right tabular-nums">{{ v.stats.total ?? '—' }}</td>
            <td class="px-3 py-3 text-right tabular-nums">{{ v.stats.new ?? '—' }}</td>
            <td class="px-3 py-3 text-right tabular-nums">{{ v.stats.hidden ?? '—' }}</td>
            <td class="px-6 py-3 text-right"><RouterLink :to="`/admin/prices/${v.id}`" class="font-semibold text-wine-700 dark:text-wine-300">Открыть</RouterLink></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section class="card mt-6 max-w-xl p-6">
    <h2 class="text-lg font-semibold">Пороги сопоставления</h2>
    <p class="mt-1 text-sm muted">«Авто» — применяются сами, «к проверке» — ждут подтверждения.</p>
    <form class="mt-4 grid grid-cols-2 gap-3" @submit.prevent="saveTh">
      <label class="text-sm">Автосопоставление, %<input v-model.number="th.match_auto_threshold" type="number" min="80" max="100" class="input mt-1" /></label>
      <label class="text-sm">Предложить к проверке, %<input v-model.number="th.match_review_threshold" type="number" min="50" max="99" class="input mt-1" /></label>
      <button class="btn-ghost col-span-2">Сохранить</button>
      <p v-if="thMsg" class="col-span-2 text-sm muted">{{ thMsg }}</p>
    </form>
  </section>
</template>
