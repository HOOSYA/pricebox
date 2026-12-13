<script setup lang="ts">
import { MAX_DEPTH, flatten, height, subtreeIds } from '@/api/catTree'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { money } from '@/api/format'
import Icon from '@/components/Icon.vue'

interface Img { id: number; thumb: string; card: string; placeholder: boolean }
interface Row {
  id: number; title: string; variety: string | null; country: string | null; stem_length_cm: number | null; pack_qty: number | null
  is_active: boolean; hidden: boolean; in_price: boolean; price: number | null; price_per_stem: number | null
  image: Img | null; photos: number; category_ids: number[]
}
interface Cat { id: number; name: string; parent_id: number | null; sort: number; is_active: boolean; keywords: string[]; count: number }

const route = useRoute()
const router = useRouter()
const tab = ref<'products' | 'categories'>(route.query.tab === 'categories' ? 'categories' : 'products')
const f = reactive({ q: String(route.query.q ?? ''), category: route.query.category ? Number(route.query.category) : 0, state: String(route.query.state ?? 'price') })
const items = ref<Row[]>([])
const total = ref(0)
const nophoto = ref(0)
const loading = ref(false)
const error = ref('')
const cats = ref<Cat[]>([])
const catName = (id: number) => cats.value.find((c) => c.id === id)?.name

async function load(append = false) {
  loading.value = true; error.value = ''
  try {
    const r = await adminApi<{ items: Row[]; total: number; nophoto: number }>('/admin/catalog/products', {
      query: { q: f.q.trim() || undefined, category: f.category || undefined, state: f.state, limit: 48, offset: append ? items.value.length : 0 } })
    items.value = append ? [...items.value, ...r.items] : r.items
    total.value = r.total; nophoto.value = r.nophoto
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
async function loadCats() { cats.value = await adminApi<Cat[]>('/admin/catalog/categories') }
let t: number | undefined
watch(() => f.q, () => { clearTimeout(t); t = window.setTimeout(() => { sync(); load() }, 300) })
watch(() => [f.category, f.state], () => { sync(); load() })
watch(tab, sync)
function sync() { router.replace({ query: { tab: tab.value === 'categories' ? 'categories' : undefined, q: f.q || undefined, category: f.category || undefined, state: f.state !== 'price' ? f.state : undefined } }) }
onMounted(() => { load(); loadCats() })

const STATES = [{ k: 'price', l: 'В прайсе' }, { k: 'nophoto', l: 'Без своего фото' }, { k: 'hidden', l: 'Скрытые' }, { k: 'out', l: 'Нет в прайсе' }, { k: 'all', l: 'Все' }]

// ---- категории
const tree = computed(() => flatten(cats.value))
/** куда можно вложить редактируемую категорию: не в себя и не в своих потомков, не глубже трёх уровней */
const parentOptions = computed(() => {
  const ec = editCat.value
  if (!ec) return []
  const own = ec.id ? subtreeIds(cats.value, ec.id) : []
  const h = ec.id ? height(cats.value, ec.id) : 1
  return tree.value.filter((x) => !own.includes(x.c.id) && x.depth + 1 + h <= MAX_DEPTH)
})
const editCat = ref<(Partial<Cat> & { keywordsText: string }) | null>(null)
const catMsg = ref('')
function openCat(c?: Cat, parent?: number) {
  editCat.value = c ? { ...c, keywordsText: c.keywords.join(', ') } : { name: '', parent_id: parent ?? null, sort: (cats.value.length + 1) * 10, is_active: true, keywordsText: '' }
}
async function saveCat() {
  const c = editCat.value!; catMsg.value = ''
  const body = { name: c.name, parent_id: c.parent_id || null, sort: Number(c.sort) || 0, is_active: c.is_active, keywords: c.keywordsText.split(',').map((x) => x.trim()).filter(Boolean) }
  try {
    cats.value = await adminApi<Cat[]>(c.id ? `/admin/catalog/categories/${c.id}` : '/admin/catalog/categories', { method: c.id ? 'PUT' : 'POST', body })
    editCat.value = null
  } catch (e) { catMsg.value = (e as Error).message }
}
async function delCat(c: Cat) {
  if (!confirm(`Удалить категорию «${c.name}»? Товары останутся, просто без этой категории.`)) return
  try { cats.value = await adminApi<Cat[]>(`/admin/catalog/categories/${c.id}`, { method: 'DELETE' }) } catch (e) { catMsg.value = (e as Error).message }
}
</script>

<template>
  <div class="flex flex-wrap items-end justify-between gap-3">
    <div>
      <h1 class="h-serif text-3xl">Каталог</h1>
      <p class="mt-1 text-sm muted">Карточки, фото и категории. Ручные правки не перезаписываются при загрузке нового прайса.</p>
    </div>
    <a href="/catalog" target="_blank" class="btn-ghost h-10 text-sm"><Icon name="grid" :size="16" />Как видят клиенты</a>
  </div>

  <div class="mt-5 flex gap-2">
    <button class="chip h-9" :class="tab === 'products' ? 'chip-active' : ''" @click="tab = 'products'">Карточки</button>
    <button class="chip h-9" :class="tab === 'categories' ? 'chip-active' : ''" @click="tab = 'categories'">Категории</button>
  </div>

  <template v-if="tab === 'products'">
    <div class="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_220px]">
      <label class="relative">
        <Icon name="search" :size="18" class="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 muted" />
        <input v-model="f.q" class="input h-11 pl-11" placeholder="Название, сорт, страна…" />
      </label>
      <select v-model.number="f.category" class="input h-11">
        <option :value="0">Все категории</option>
        <option v-for="x in tree" :key="x.c.id" :value="x.c.id">{{ '— '.repeat(x.depth) }}{{ x.c.name }} ({{ x.c.count }})</option>
      </select>
    </div>
    <div class="no-scrollbar mt-3 flex gap-2 overflow-x-auto">
      <button v-for="s in STATES" :key="s.k" class="chip h-8 shrink-0 px-3 text-xs" :class="f.state === s.k ? 'chip-active' : ''" @click="f.state = s.k">
        {{ s.l }}<span v-if="s.k === 'nophoto' && nophoto" class="rounded-full bg-amber-400 px-1.5 text-[10px] font-bold text-amber-950">{{ nophoto }}</span>
      </button>
    </div>
    <p class="mt-3 text-sm muted">{{ total }} карточек</p>
    <p v-if="error" class="card mt-3 p-4 text-sm">{{ error }}</p>

    <div class="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-6">
      <RouterLink v-for="p in items" :key="p.id" :to="`/admin/catalog/${p.id}`" class="card group flex flex-col overflow-hidden transition hover:shadow-lift" :class="p.hidden ? 'opacity-60' : ''">
        <div class="relative aspect-[4/5] w-full shrink-0 overflow-hidden bg-wine-50 dark:bg-night-line">
          <img v-if="p.image" :src="p.image.thumb" :alt="p.title" class="absolute inset-0 h-full w-full object-cover" loading="lazy" />
          <span v-if="!p.photos" class="absolute left-2 top-2 rounded-full bg-amber-400/95 px-2 py-0.5 text-[10px] font-bold text-amber-950">фото вида</span>
          <span v-if="p.hidden" class="absolute right-2 top-2 rounded-full bg-stone-800/80 px-2 py-0.5 text-[10px] font-bold text-white">скрыт</span>
          <span v-else-if="!p.in_price" class="absolute right-2 top-2 rounded-full bg-stone-500/80 px-2 py-0.5 text-[10px] font-bold text-white">нет в прайсе</span>
          <span class="absolute bottom-2 right-2 grid h-8 w-8 place-items-center rounded-full bg-white/90 text-wine-800 opacity-0 shadow transition group-hover:opacity-100"><Icon name="edit" :size="16" /></span>
        </div>
        <div class="flex flex-1 flex-col p-3">
          <p class="line-clamp-2 min-h-[2.5em] text-sm font-semibold leading-tight">{{ p.title }}</p>
          <p class="mt-1 truncate text-[11px] muted">{{ p.category_ids.map(catName).filter(Boolean).join(', ') || 'без категории' }}</p>
          <p class="mt-auto pt-1 text-sm font-bold tabular-nums">{{ p.price != null ? money(p.price) : '—' }}</p>
        </div>
      </RouterLink>
    </div>
    <button v-if="items.length < total" class="btn-ghost mx-auto mt-4 flex" :disabled="loading" @click="load(true)">Показать ещё</button>
  </template>

  <section v-else class="card mt-4 max-w-3xl p-5">
    <div class="flex items-center justify-between gap-3">
      <p class="text-sm muted">Порядок — как в каталоге. По ключевым словам новые позиции попадают в категорию сами.</p>
      <button class="btn-primary h-10 shrink-0 text-sm" @click="openCat()"><Icon name="plus" :size="16" />Категория</button>
    </div>
    <p v-if="catMsg" class="mt-3 text-sm text-red-700 dark:text-red-300">{{ catMsg }}</p>
    <ul class="mt-4 divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="x in tree" :key="x.c.id" class="flex items-center gap-2" :class="[x.c.is_active ? '' : 'opacity-50', x.depth ? 'py-1 text-sm' : 'py-2']"
        :style="{ paddingLeft: `${x.depth * 22}px` }">
        <span v-if="x.depth" class="h-4 w-3 shrink-0 rounded-bl border-b border-l border-wine-200 dark:border-night-line" />
        <span class="min-w-0 flex-1" :class="x.depth ? '' : 'font-medium'">{{ x.c.name }} <span class="text-xs tabular-nums muted">{{ x.c.count }}</span></span>
        <button v-if="x.depth < MAX_DEPTH - 1" class="rounded-xl px-2 py-1 text-xs font-semibold text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line" @click="openCat(undefined, x.c.id)">+ подкатегория</button>
        <button class="grid h-8 w-8 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Изменить" @click="openCat(x.c)"><Icon name="edit" :size="15" /></button>
        <button class="grid h-8 w-8 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Удалить" @click="delCat(x.c)"><Icon name="trash" :size="15" /></button>
      </li>
    </ul>

    <form v-if="editCat" class="mt-4 grid gap-2 rounded-2xl bg-wine-50/60 p-4 dark:bg-night-line/50 sm:grid-cols-2" @submit.prevent="saveCat">
      <p class="font-semibold sm:col-span-2">{{ editCat.id ? 'Категория' : 'Новая категория' }}</p>
      <input v-model="editCat.name" class="input h-10 text-sm" placeholder="Название" required maxlength="120" />
      <select v-model="editCat.parent_id" class="input h-10 text-sm">
        <option :value="null">Верхний уровень</option>
        <option v-for="x in parentOptions" :key="x.c.id" :value="x.c.id">Внутри «{{ x.path.join(' › ') }}»</option>
      </select>
      <input v-model.number="editCat.sort" type="number" class="input h-10 text-sm" placeholder="Порядок" />
      <label class="flex items-center gap-2 text-sm"><input v-model="editCat.is_active" type="checkbox" class="h-4 w-4 accent-wine-700" />Показывать в каталоге</label>
      <input v-model="editCat.keywordsText" class="input h-10 text-sm sm:col-span-2" placeholder="Ключевые слова через запятую: роз, rose" />
      <div class="flex gap-2 sm:col-span-2">
        <button type="button" class="btn-ghost h-10 flex-1 text-sm" @click="editCat = null">Отмена</button>
        <button class="btn-primary h-10 flex-1 text-sm">Сохранить</button>
      </div>
    </form>
  </section>
</template>
