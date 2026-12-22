<script setup lang="ts">
// Только для разработчика: каталог срезки поставщика Crocus (crocusshop.onflorisoft.cloud). Потом — источник для предзаказа.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { dateTime, plural } from '@/api/format'
import Icon from '@/components/Icon.vue'

interface Tier { min_qty: number | null; unit: string; price: number | null; text: string }
interface Item {
  id: string; name: string; name_en: string; photo: string | null; thumb?: string; group: string | null; section: string; section_name: string
  length_cm: number | null; weight_g: number | null; color?: string; grower?: string; country?: string; quality?: string
  packs: number | null; per_pack: number | null; stems: number | null; price: number | null; currency: string | null
  price_tiers: Tier[]; presale: boolean; lots?: string[]; url: string; attrs: Record<string, string>
}
interface Status { state: 'running' | 'done' | 'error'; section?: string | null; name?: string; n?: number; of?: number; error?: string; at: string }
interface Resp {
  fetched_at: string | null; refreshing: boolean; status: Status | null; total: number; offset: number; items: Item[]
  stats: { count: number; by_group: Record<string, number>; by_section: Record<string, number>; with_price: number } | null
  meta: { duration_s: number; requests: number; bytes: number; errors: string[]; authenticated: boolean } | null
}

const router = useRouter()
const allowed = ref<boolean | null>(null)
const data = ref<Resp | null>(null)
const items = ref<Item[]>([])
const error = ref('')
const loading = ref(false)
const q = ref('')
const group = ref('')
const open = ref<string | null>(null)
const PAGE = 60

let reqId = 0
async function load(more = false, refresh = false) {
  const seq = ++reqId
  const before = data.value?.fetched_at
  loading.value = true
  try {
    const p = new URLSearchParams({ q: q.value.trim(), group: group.value, offset: String(more ? items.value.length : 0), limit: String(PAGE) })
    if (refresh) p.set('refresh', '1')
    const d = await adminApi<Resp>(`/admin/dev/crocus?${p}`)
    if (seq !== reqId) return // пришёл поздний ответ — свежий уже запрошен
    if (more && d.fetched_at !== before) { data.value = d; items.value = []; return load() } // каталог обновился между страницами
    data.value = d
    items.value = more ? [...items.value, ...d.items] : d.items
    error.value = ''
  } catch (e) { if (seq === reqId) error.value = (e as Error).message } finally { if (seq === reqId) loading.value = false }
  if (seq === reqId) poll()
}

// пока идёт выгрузка — раз в 4 с спрашиваем ход
let timer = 0
function poll() {
  clearTimeout(timer)
  // опрос только пока идёт выгрузка и пользователь не листал «Ещё» (иначе сбросим подгруженное)
  if (data.value?.refreshing) timer = window.setTimeout(() => (loading.value || items.value.length > PAGE ? poll() : load(false)), 4000)
}
onBeforeUnmount(() => clearTimeout(timer))

let qt = 0
watch(q, () => { clearTimeout(qt); qt = window.setTimeout(() => load(), 350) })
watch(group, () => load())

onMounted(async () => {
  try {
    const me = await adminApi<{ role: string }>('/admin/auth/account')
    allowed.value = me.role === 'developer'
  } catch { allowed.value = false }
  if (!allowed.value) { router.replace('/admin'); return }
  load()
})

const groups = computed(() => Object.entries(data.value?.stats?.by_group ?? {}))
const money = (v: number | null, cur: string | null) => v == null ? '' : `${v.toLocaleString('ru-RU', { minimumFractionDigits: 2 })} ${cur === 'EUR' ? '€' : cur || ''}`
const progress = computed(() => {
  const s = data.value?.status
  if (!data.value?.refreshing || !s) return ''
  return s.n ? `Загружаю ${s.n} из ${s.of}: ${s.name || s.section}` : 'Загружаю…'
})
const extra = (it: Item) => Object.entries(it.attrs || {})
const RUB_PER_EUR = 200 // примерный курс закупки
const rub = (it: Item) => it.price != null && it.currency === 'EUR'
  ? `${Math.round(it.price * RUB_PER_EUR).toLocaleString('ru-RU')} ₽` : ''
// Floriday (CloudFront) отдаёт уменьшенную копию по ?width=: ~10 КБ вместо ~700 КБ.
// Большие файлы с зарубежных CDN у российских операторов часто «замерзают» после ~16 КБ, мелкие проходят.
const thumb = (u: string) => (/^https:\/\/image\.floriday\.io\//.test(u) && !u.includes('?') ? `${u}?width=200` : u)
</script>

<template>
  <div v-if="allowed">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <h1 class="h-serif text-3xl">Crocus</h1>
        <p class="mt-0.5 text-sm muted">
          <template v-if="data?.stats">{{ data.stats.count }} {{ plural(data.stats.count, 'позиция', 'позиции', 'позиций') }} срезки</template>
          <template v-if="data?.fetched_at"> · {{ dateTime(data.fetched_at) }}</template>
        </p>
      </div>
      <button class="btn-primary h-11 shrink-0 px-4 text-sm" :disabled="data?.refreshing" @click="load(false, true)">
        <Icon name="refresh" :size="17" :class="data?.refreshing ? 'animate-spin' : ''" />Обновить
      </button>
    </div>

    <p v-if="progress" class="card mt-3 px-4 py-3 text-sm">{{ progress }}</p>
    <p v-if="data?.status?.state === 'error' && !data.refreshing" class="card mt-3 px-4 py-3 text-sm text-red-700 dark:text-red-300">Ошибка: {{ data.status.error }}</p>
    <p v-if="error" class="card mt-3 px-4 py-3 text-sm text-red-700 dark:text-red-300">{{ error }}</p>
    <details v-if="data?.meta?.errors?.length" class="mt-2 text-xs muted">
      <summary>Замечания при выгрузке: {{ data.meta.errors.length }}</summary>
      <p v-for="(e, i) in data.meta.errors" :key="i" class="mt-1 break-all">{{ e }}</p>
    </details>

    <div class="relative mt-4">
      <Icon name="search" :size="18" class="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 muted" />
      <input v-model="q" class="input pl-11" type="search" placeholder="Название, производитель…" enterkeyhint="search" />
    </div>

    <div v-if="groups.length" class="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 pb-1 sm:mx-0 sm:flex-wrap sm:px-0">
      <button class="chip h-9" :class="!group ? 'chip-active' : ''" @click="group = ''">Все</button>
      <button v-for="[g, n] in groups" :key="g" class="chip h-9" :class="group === g ? 'chip-active' : ''" @click="group = group === g ? '' : g">
        {{ g }}<span class="tabular-nums opacity-60">{{ n }}</span>
      </button>
    </div>

    <p v-if="data && (q || group)" class="mt-3 px-1 text-sm muted">Найдено: {{ data.total }}</p>

    <div v-if="data && !items.length && !loading" class="card mt-5 grid place-items-center p-10 text-center">
      <Icon name="flower" :size="32" class="text-wine-300" />
      <p class="mt-3 font-semibold">{{ data.refreshing ? 'Каталог загружается' : 'Ничего не найдено' }}</p>
      <p class="mt-1 text-sm muted">{{ data.refreshing ? 'Это займёт 2–4 минуты' : 'Измените поиск или группу' }}</p>
    </div>

    <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
      <article v-for="it in items" :key="it.section + it.id" class="card flex min-w-0 gap-3 p-3" @click="open = open === it.section + it.id ? null : it.section + it.id">
        <div class="h-24 w-24 shrink-0 overflow-hidden rounded-xl bg-wine-50 dark:bg-night-line">
          <img v-if="it.photo" :src="it.thumb || thumb(it.photo)" alt="" loading="lazy" referrerpolicy="no-referrer" class="h-full w-full object-cover" />
          <div v-else class="grid h-full w-full place-items-center"><Icon name="image" :size="22" class="text-wine-300" /></div>
        </div>
        <div class="min-w-0 flex-1">
          <p class="font-semibold leading-tight [overflow-wrap:anywhere]">{{ it.name }}</p>
          <p v-if="it.name_en && it.name_en !== it.name" class="truncate text-xs muted">{{ it.name_en }}</p>
          <p class="mt-1 text-xs muted">
            <template v-if="it.length_cm">{{ it.length_cm }} см</template>
            <template v-if="it.color"> · {{ it.color }}</template>
            <template v-if="it.grower"> · {{ it.grower }}</template>
            <template v-if="it.country"> · {{ it.country }}</template>
          </p>
          <div class="mt-1.5 flex items-end justify-between gap-2">
            <p class="text-xs">
              <template v-if="it.packs != null">{{ it.packs }} × {{ it.per_pack }}</template>
              <span v-if="it.stems != null" class="muted"> = {{ it.stems }} шт</span>
            </p>
            <p class="shrink-0 font-bold tabular-nums">{{ it.price == null ? 'цена скрыта' : rub(it) ? `≈ ${rub(it)}` : money(it.price, it.currency) }}</p>
          </div>
          <p class="mt-1 truncate text-[11px] muted">{{ it.group || '—' }} · {{ it.section_name }}<template v-if="it.presale"> · предпродажа</template></p>
          <div v-if="open === it.section + it.id" class="mt-2 space-y-0.5 border-t border-wine-50 pt-2 text-xs dark:border-night-line" @click.stop>
            <p v-if="it.price != null"><span class="muted">Цена у поставщика:</span> {{ money(it.price, it.currency) }}</p>
            <p v-for="t in it.price_tiers" :key="t.text">{{ t.text }}</p>
            <p v-for="[k, v] in extra(it)" :key="k" class="[overflow-wrap:anywhere]"><span class="muted">{{ k }}:</span> {{ v }}</p>
            <p class="muted">{{ it.lots && it.lots.length > 1 ? `Партий: ${it.lots.length} (${it.lots.join(', ')})` : `Код партии: ${it.id}` }}</p>
            <a :href="it.url" target="_blank" rel="noopener" class="font-medium text-wine-700 dark:text-wine-200">Открыть у Crocus</a>
          </div>
        </div>
      </article>
    </div>

    <button v-if="data && items.length < data.total" class="btn-ghost mt-4 h-12 w-full text-sm" :disabled="loading" @click="load(true)">
      Ещё {{ Math.min(PAGE, data.total - items.length) }} из {{ data.total - items.length }}
    </button>
    <p v-if="data?.meta" class="mt-4 text-center text-[11px] muted">
      {{ data.meta.requests }} запросов · {{ Math.round(data.meta.bytes / 1048576) }} МБ · {{ data.meta.duration_s }} с<template v-if="data.meta.authenticated"> · с входом</template>
    </p>
  </div>
</template>
