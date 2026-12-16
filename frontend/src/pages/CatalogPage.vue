<script setup lang="ts">
import { chain } from '@/api/catTree'
import { itemIcon, packWord, vocab } from '@/api/format'
import { computed, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '@/api/client'
import type { Category, Facets, Product } from '@/api/types'
import { useInfo } from '@/stores/info'
import { useAuth } from '@/stores/auth'
import { useCart, usePreCart } from '@/stores/cart'
import { closesText, usePreorder } from '@/composables/preorder'
import ProductCard from '@/components/ProductCard.vue'
import BottomSheet from '@/components/BottomSheet.vue'
import Icon from '@/components/Icon.vue'
import ChipScroller from '@/components/ChipScroller.vue'
import SearchSuggest from '@/components/SearchSuggest.vue'
import AccessBanner from '@/components/AccessBanner.vue'
import CustomItemSheet from '@/components/CustomItemSheet.vue'
import { useAccess } from '@/composables/access'

type Sort = 'name' | 'price_asc' | 'price_desc' | 'new'
type Flag = '' | 'mine' | 'new' | 'cheaper' | 'back'
const props = defineProps<{ mode?: 'price' | 'preorder' }>()
const pre = props.mode === 'preorder'
const PAGE = 24
const route = useRoute()
const router = useRouter()
const info = useInfo()
const auth = useAuth()
const access = useAccess()
const { preorder } = usePreorder()
// Карточки кладут товар в корзину своего режима: предзаказ — отдельная корзина
const cart = pre ? usePreCart() : useCart()
provide('cart', cart)
const base = pre ? '/preorder' : '/catalog'
const closed = ref(false) // предзаказ закрылся, пока страница была открыта
// Категории предзаказа считаются по всему каталогу, а не по текущему прайсу
const preCats = ref<Category[]>([])
const cats = computed(() => (pre ? preCats.value : info.categories))
const rootCats = computed(() => cats.value.filter((c) => !c.parent_id && c.count > 0))
// Подписи фильтра «Тип упаковки»: штучные единицы — «поштучно», остальные — слово упаковки из словаря
const unitFilter = (u: string) => (u === 'piece' || u === 'stem' ? 'поштучно' : packWord(u))
// Цены закрыты — сортировка по цене недоступна (сервер её всё равно не применит)
watch(() => access.open.value, (o) => { if (!o && f.sort.startsWith('price')) f.sort = 'name' }, { immediate: true })

const items = ref<Product[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
const facets = ref<Facets | null>(null)
const showFilters = ref(false)
const sentinel = ref<HTMLElement | null>(null)

const arr = (v: unknown) => (Array.isArray(v) ? v : v != null ? [v] : []).map(String)
const f = reactive({
  q: String(route.query.q ?? ''),
  category: route.query.category ? Number(route.query.category) : null as number | null,
  sort: (route.query.sort as Sort) || 'name',
  price_min: route.query.price_min ? Number(route.query.price_min) : null as number | null,
  price_max: route.query.price_max ? Number(route.query.price_max) : null as number | null,
  length: arr(route.query.length),
  color: arr(route.query.color),
  country: arr(route.query.country),
  unit: arr(route.query.unit),
  flag: (String(route.query.flag ?? '') as Flag),
})
const activeFilters = computed(() =>
  [f.price_min, f.price_max].filter((x) => x != null).length + f.length.length + f.color.length + f.country.length + f.unit.length)

let ctrl: AbortController | null = null
async function load(reset: boolean) {
  if (loading.value && !reset) return
  if (!reset && items.value.length >= total.value && total.value) return
  ctrl?.abort()
  ctrl = new AbortController()
  loading.value = true
  error.value = ''
  try {
    const r = await api<{ items: Product[]; total: number }>(`${base}/products`, {
      signal: ctrl.signal,
      query: { q: f.q.trim(), category: f.category ?? undefined, sort: f.sort, price_min: f.price_min ?? undefined,
        price_max: f.price_max ?? undefined, length: f.length, color: f.color, country: f.country, unit: f.unit,
        flag: f.flag || undefined, limit: PAGE, offset: reset ? 0 : items.value.length },
    })
    items.value = reset ? r.items : [...items.value, ...r.items]
    total.value = r.total
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) { closed.value = true; items.value = []; total.value = 0 }
    else if ((e as Error).name !== 'AbortError') error.value = (e as Error).message
  } finally { loading.value = false }
}

let t: ReturnType<typeof setTimeout>
watch(() => ({ ...f }), () => {
  clearTimeout(t)
  t = setTimeout(() => {
    const query: Record<string, string | string[]> = {}
    if (f.q.trim()) query.q = f.q.trim()
    if (f.category) query.category = String(f.category)
    if (f.sort !== 'name') query.sort = f.sort
    if (f.price_min != null) query.price_min = String(f.price_min)
    if (f.price_max != null) query.price_max = String(f.price_max)
    for (const k of ['length', 'color', 'country', 'unit'] as const) if (f[k].length) query[k] = f[k]
    if (f.flag) query.flag = f.flag
    router.replace({ query })
    load(true)
  }, 250)
}, { deep: true })

let io: IntersectionObserver
onMounted(async () => {
  info.load().catch(() => {})
  api<Facets>(`${base}/facets`).then((x) => (facets.value = x)).catch(() => {})
  if (pre) api<Category[]>('/preorder/categories').then((x) => (preCats.value = x)).catch(() => {})
  await load(true)
  io = new IntersectionObserver((e) => { if (e[0].isIntersecting && !loading.value && items.value.length < total.value) load(false) }, { rootMargin: '600px' })
  if (sentinel.value) io.observe(sentinel.value)
})
onBeforeUnmount(() => io?.disconnect())

type ListKey = 'length' | 'color' | 'country' | 'unit'
const filterGroups = computed(() => {
  const x = facets.value
  if (!x) return []
  const groups: { key: ListKey; title: string; values: string[]; label: (v: string) => string }[] = [
    { key: 'length', title: vocab.value.length || 'Длина', values: x.lengths.map(String), label: (v) => `${v} см` },
    { key: 'color', title: 'Цвет', values: x.colors, label: (v) => v },
    { key: 'country', title: 'Страна', values: x.countries, label: (v) => v },
    { key: 'unit', title: 'Тип упаковки', values: x.units, label: (v) => unitFilter(v) },
  ]
  return groups.filter((g) => g.values.length)
})

const collapsed = reactive<Record<string, boolean>>({})
const expanded = reactive<Record<string, boolean>>({})
function toggle(list: string[], v: string) { const i = list.indexOf(v); i >= 0 ? list.splice(i, 1) : list.push(v) }
// Категории до трёх уровней: «Розы › Роза кустовая › Экуанрос»
const path = computed(() => chain(cats.value, f.category))
const rootSelected = computed(() => path.value[0]?.id ?? null)
const midSelected = computed(() => path.value[1]?.id ?? null)
const kidsOf = (id: number | null) => (id ? cats.value.filter((c) => c.parent_id === id && c.count > 0) : [])
const subcats = computed(() => kidsOf(rootSelected.value))
const subsubcats = computed(() => kidsOf(midSelected.value))
function pickCategory(id: number | null) { f.category = id; window.scrollTo({ top: 0, behavior: 'smooth' }) }
const chips = computed(() => {
  const out: { key: string; label: string; clear: () => void }[] = []
  if (f.price_min != null) out.push({ key: 'pmin', label: `от ${f.price_min} ₽`, clear: () => (f.price_min = null) })
  if (f.price_max != null) out.push({ key: 'pmax', label: `до ${f.price_max} ₽`, clear: () => (f.price_max = null) })
  for (const g of filterGroups.value) for (const v of f[g.key]) out.push({ key: g.key + v, label: g.label(v), clear: () => toggle(f[g.key], v) })
  return out
})
const showTop = ref(false)
const toTop = () => window.scrollTo({ top: 0, behavior: 'smooth' })
const onScroll = () => (showTop.value = window.scrollY > 900)
onMounted(() => window.addEventListener('scroll', onScroll, { passive: true }))
onBeforeUnmount(() => window.removeEventListener('scroll', onScroll))
// Телефон: пока печатают — компактные подсказки над клавиатурой; «Показать все» / «Найти» — к полной выдаче
const touch = typeof matchMedia !== 'undefined' && matchMedia('(pointer: coarse)').matches
const searchBox = ref<HTMLElement | null>(null)
const suggest = ref(false)
function showAll() { suggest.value = false; (document.activeElement as HTMLElement | null)?.blur(); window.scrollTo({ top: 0 }) }
function resetFilters() { Object.assign(f, { price_min: null, price_max: null, length: [], color: [], country: [], unit: [], flag: '' }) }
// Быстрые подборки над выдачей: «Я заказывал», «Новинки», «Подешевело», «Снова в продаже»
const flags = computed(() => {
  const pr = info.info?.price
  const out: { key: Flag; label: string; icon: string; n?: number }[] = []
  if (auth.isAuthed) out.push({ key: 'mine', label: 'Я заказывал', icon: 'history' })
  if (!pre && pr?.new_items) out.push({ key: 'new', label: 'Новинки', icon: 'sparkle', n: pr.new_items })
  if (!pre && pr?.cheaper) out.push({ key: 'cheaper', label: 'Подешевело', icon: 'arrow-down', n: pr.cheaper })
  if (!pre && pr?.back) out.push({ key: 'back', label: 'Снова в продаже', icon: 'refresh', n: pr.back })
  return out
})
function pickFlag(k: Flag) { f.flag = f.flag === k ? '' : k; window.scrollTo({ top: 0, behavior: 'smooth' }) }
const showSwitch = computed(() => pre || preorder.value.open)
const priceSorts = computed(() => access.open.value && !(pre && preorder.value.show_prices === false))
// Своя позиция предзаказа: чего нет в каталоге (из поиска — подставляем запрос)
const custom = reactive({ open: false, initial: '' })
function openCustom(initial = '') { custom.initial = initial; custom.open = true }
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-7xl">
    <!-- Шапка: поиск + категории (на телефоне и планшете) -->
    <div class="sticky top-0 z-30 bg-cream/90 pb-2 pt-3 lg:top-16 backdrop-blur-xl dark:bg-night/90" :style="{ paddingTop: 'calc(var(--safe-top) + 12px)' }">
      <!-- Прайс / Предзаказ: переключатель есть, только пока предзаказ открыт -->
      <nav v-if="showSwitch" class="seg mx-4 mb-2.5 lg:mx-auto lg:max-w-sm" aria-label="Раздел каталога">
        <RouterLink to="/catalog" class="seg-item" :class="{ 'seg-on': !pre }">Прайс</RouterLink>
        <RouterLink to="/preorder" class="seg-item" :class="{ 'seg-on': pre }">Предзаказ</RouterLink>
      </nav>
      <div class="flex gap-2 px-4">
        <form ref="searchBox" class="relative flex-1" role="search" @submit.prevent="showAll">
          <Icon name="search" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-wine-400" />
          <input v-model="f.q" type="search" enterkeyhint="search" :placeholder="info.info?.brand?.search_hint || 'Поиск'" class="input pl-11 pr-10" aria-label="Поиск"
            autocomplete="off" @focus="suggest = touch" @input="suggest = touch" />
          <button v-if="f.q" type="button" class="absolute right-2 top-1/2 grid h-8 w-8 -translate-y-1/2 place-items-center rounded-full muted" aria-label="Очистить поиск" @mousedown.prevent @click="f.q = ''"><Icon name="x" :size="16" /></button>
        </form>
        <SearchSuggest :q="f.q" :open="suggest && !pre" :anchor="searchBox" @all="showAll" @close="suggest = false" />
        <button class="relative grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-white text-wine-800 shadow-card dark:bg-night-card dark:text-wine-100 lg:hidden"
          aria-label="Фильтры" @click="showFilters = true">
          <Icon name="filter" />
          <span v-if="activeFilters" class="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-wine-700 px-1 text-[10px] font-bold text-white">{{ activeFilters }}</span>
        </button>
      </div>
      <ChipScroller class="mt-3 lg:hidden" :active-key="rootSelected">
        <button class="chip snap-start" :class="{ 'chip-active': !f.category }" :data-active="!f.category" @click="pickCategory(null)">Все</button>
        <button v-for="c in rootCats" :key="c.id" class="chip snap-start whitespace-nowrap" :class="{ 'chip-active': rootSelected === c.id }"
          :data-active="rootSelected === c.id" @click="pickCategory(c.id)">
          {{ c.name }} <span class="opacity-60">{{ c.count }}</span>
        </button>
      </ChipScroller>
      <ChipScroller v-if="subcats.length" class="mt-2 lg:hidden" :active-key="midSelected ?? f.category">
        <button class="chip h-8 snap-start text-xs" :class="{ 'chip-active': f.category === rootSelected }" :data-active="f.category === rootSelected" @click="pickCategory(rootSelected)">Все</button>
        <button v-for="c in subcats" :key="c.id" class="chip h-8 snap-start whitespace-nowrap text-xs" :class="{ 'chip-active': midSelected === c.id }" :data-active="midSelected === c.id" @click="pickCategory(c.id)">{{ c.name }}</button>
      </ChipScroller>
      <ChipScroller v-if="subsubcats.length" class="mt-2 lg:hidden" :active-key="f.category">
        <button class="chip h-7 snap-start px-3 text-xs" :class="{ 'chip-active': f.category === midSelected }" :data-active="f.category === midSelected" @click="pickCategory(midSelected)">Все</button>
        <button v-for="c in subsubcats" :key="c.id" class="chip h-7 snap-start whitespace-nowrap px-3 text-xs" :class="{ 'chip-active': f.category === c.id }" :data-active="f.category === c.id" @click="pickCategory(c.id)">{{ c.name }}</button>
      </ChipScroller>
    </div>

    <div class="lg:grid lg:grid-cols-[250px_1fr] lg:gap-6 lg:px-4">
      <!-- Боковая панель (десктоп): категории и фильтры всегда на виду -->
      <aside class="hidden lg:block">
        <div class="nice-scroll sticky top-[8.75rem] max-h-[calc(100dvh-9.75rem)] space-y-4 overflow-y-auto pb-6 pr-1.5">
          <nav class="card p-3" aria-label="Категории">
            <p class="px-2 pb-2 pt-1 text-[11px] font-semibold uppercase tracking-wider muted">Категории</p>
            <button class="cat-row" :class="{ 'cat-row-active': !f.category }" @click="pickCategory(null)">
              <span class="truncate">Все позиции</span><span class="cat-count">{{ (pre ? preorder.items : info.info?.price?.items) ?? '' }}</span>
            </button>
            <template v-for="c in rootCats" :key="c.id">
              <button class="cat-row" :class="f.category === c.id ? 'cat-row-active' : rootSelected === c.id ? 'cat-row-open' : ''" @click="pickCategory(c.id)">
                <span class="truncate">{{ c.name }}</span><span class="cat-count">{{ c.count }}</span>
              </button>
              <div v-if="rootSelected === c.id && subcats.length" class="mb-1 ml-4 mt-0.5 space-y-0.5 border-l-2 border-wine-100 pl-2 dark:border-night-line">
                <template v-for="sc in subcats" :key="sc.id">
                  <button class="flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 text-left text-[13px] transition"
                    :class="f.category === sc.id ? 'bg-wine-50 font-semibold text-wine-800 dark:bg-night-line dark:text-wine-50' : midSelected === sc.id ? 'font-semibold text-wine-800 dark:text-wine-50' : 'muted hover:bg-wine-50/60 hover:text-wine-800 dark:hover:bg-night-line'"
                    @click="pickCategory(sc.id)">
                    <span class="truncate">{{ sc.name }}</span><span class="text-[11px] tabular-nums opacity-70">{{ sc.count }}</span>
                  </button>
                  <div v-if="midSelected === sc.id && subsubcats.length" class="mb-1 ml-3 space-y-0.5 border-l-2 border-wine-100 pl-2 dark:border-night-line">
                    <button v-for="ssc in subsubcats" :key="ssc.id" class="flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1 text-left text-[12.5px] transition"
                      :class="f.category === ssc.id ? 'bg-wine-50 font-semibold text-wine-800 dark:bg-night-line dark:text-wine-50' : 'muted hover:bg-wine-50/60 hover:text-wine-800 dark:hover:bg-night-line'"
                      @click="pickCategory(ssc.id)">
                      <span class="truncate">{{ ssc.name }}</span><span class="text-[11px] tabular-nums opacity-70">{{ ssc.count }}</span>
                    </button>
                  </div>
                </template>
              </div>
            </template>
          </nav>

          <div class="card p-3">
            <div class="flex items-center justify-between px-2 pb-1 pt-1">
              <p class="text-[11px] font-semibold uppercase tracking-wider muted">Фильтры<template v-if="activeFilters"> · {{ activeFilters }}</template></p>
              <button v-if="activeFilters" class="text-xs font-semibold text-wine-700 hover:underline dark:text-wine-300" @click="resetFilters">Сбросить</button>
            </div>
            <section v-if="facets?.price" class="border-b border-wine-50 px-2 py-3 dark:border-night-line">
              <p class="mb-2 text-sm font-semibold">{{ vocab.price_per_unit }}</p>
              <div class="flex items-center gap-2">
                <label class="relative flex-1"><input v-model.number="f.price_min" type="number" min="0" :placeholder="`${Math.floor(facets.price.min)}`" class="input h-9 rounded-xl pl-7 pr-2 text-sm" /><span class="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-xs muted">от</span></label>
                <span class="muted">—</span>
                <label class="relative flex-1"><input v-model.number="f.price_max" type="number" min="0" :placeholder="`${Math.ceil(facets.price.max)}`" class="input h-9 rounded-xl pl-7 pr-2 text-sm" /><span class="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-xs muted">до</span></label>
                <span class="text-sm muted">₽</span>
              </div>
            </section>
            <section v-for="(g, gi) in filterGroups" :key="g.key" class="px-2 py-3" :class="{ 'border-b border-wine-50 dark:border-night-line': gi < filterGroups.length - 1 }">
              <button class="flex w-full items-center justify-between text-left text-sm font-semibold" :aria-expanded="!collapsed[g.key]" @click="collapsed[g.key] = !collapsed[g.key]">
                <span>{{ g.title }}<span v-if="f[g.key].length" class="ml-1.5 rounded-full bg-wine-700 px-1.5 py-0.5 text-[10px] font-bold text-white">{{ f[g.key].length }}</span></span>
                <Icon name="chevron" :size="16" class="muted transition" :class="collapsed[g.key] ? '' : 'rotate-90'" />
              </button>
              <template v-if="!collapsed[g.key]">
                <div v-if="g.key === 'length' || g.key === 'unit'" class="mt-2.5 flex flex-wrap gap-1.5">
                  <button v-for="v in g.values" :key="v" class="chip h-8 px-3 text-xs" :class="{ 'chip-active': f[g.key].includes(v) }" @click="toggle(f[g.key], v)">{{ g.label(v) }}</button>
                </div>
                <ul v-else class="mt-1.5 space-y-0.5">
                  <li v-for="v in (expanded[g.key] ? g.values : g.values.slice(0, 7))" :key="v">
                    <label class="flex cursor-pointer items-center gap-2.5 rounded-xl px-1.5 py-1.5 text-sm transition hover:bg-wine-50/70 dark:hover:bg-night-line">
                      <input type="checkbox" class="peer sr-only" :checked="f[g.key].includes(v)" @change="toggle(f[g.key], v)" />
                      <span class="grid h-[18px] w-[18px] shrink-0 place-items-center rounded-md border-2 border-wine-200 text-white transition peer-checked:border-wine-700 peer-checked:bg-wine-700 peer-focus-visible:ring-2 peer-focus-visible:ring-wine-300 dark:border-night-line">
                        <Icon v-if="f[g.key].includes(v)" name="check" :size="12" />
                      </span>
                      <span class="truncate" :class="f[g.key].includes(v) ? 'font-medium text-wine-800 dark:text-wine-50' : ''">{{ g.label(v) }}</span>
                    </label>
                  </li>
                </ul>
                <button v-if="g.key !== 'length' && g.key !== 'unit' && g.values.length > 7" class="mt-1 px-1.5 text-xs font-semibold text-wine-700 hover:underline dark:text-wine-300"
                  @click="expanded[g.key] = !expanded[g.key]">{{ expanded[g.key] ? 'Свернуть' : `Показать все (${g.values.length})` }}</button>
              </template>
            </section>
          </div>
        </div>
      </aside>

      <section class="min-w-0">
        <div v-if="pre && !closed" class="mx-4 mb-3 flex items-center gap-3 rounded-3xl bg-gradient-to-r from-wine-700 to-wine-800 px-4 py-3 text-white shadow-card lg:mx-0">
          <span class="hidden h-10 w-10 shrink-0 place-items-center rounded-2xl bg-white/15 sm:grid"><Icon name="calendar" :size="20" /></span>
          <div class="min-w-0 flex-1 leading-tight">
            <p class="text-sm font-semibold">Предзаказ</p>
            <p class="truncate text-xs text-wine-100/90">{{ preorder.closes_at ? `Принимаем ${closesText(preorder.closes_at)}` : 'Весь каталог' }}</p>
          </div>
          <button type="button" class="flex h-9 shrink-0 items-center gap-1 rounded-full bg-white px-3 text-[13px] font-semibold text-wine-800 active:bg-wine-50" @click="openCustom()">
            <Icon name="plus" :size="15" />Своя позиция</button>
        </div>
        <ChipScroller v-if="flags.length && !closed" class="mb-2" flush-lg :active-key="f.flag">
          <button v-for="x in flags" :key="x.key" class="chip h-9 snap-start px-3.5 text-[13px]" :class="{ 'chip-active': f.flag === x.key }"
            :data-active="f.flag === x.key" @click="pickFlag(x.key)">
            <Icon :name="x.icon" :size="15" />{{ x.label }}<span v-if="x.n" class="opacity-60">{{ x.n }}</span>
          </button>
        </ChipScroller>
        <div class="flex items-center justify-between gap-3 px-4 pb-2 pt-1 text-sm lg:px-0">
          <span class="muted">{{ total }} позиций</span>
          <select v-model="f.sort" class="rounded-xl bg-transparent py-1 pr-1 text-right font-medium text-wine-800 outline-none dark:text-wine-100" aria-label="Сортировка">
            <option value="name">По названию</option>
            <template v-if="priceSorts">
              <option value="price_asc">Сначала дешёвые</option>
              <option value="price_desc">Сначала дорогие</option>
            </template>
            <option value="new">Сначала новые</option>
          </select>
        </div>
        <div v-if="chips.length" class="no-scrollbar flex gap-2 overflow-x-auto px-4 pb-3 lg:flex-wrap lg:px-0">
          <button v-for="c in chips" :key="c.key" class="chip h-8 shrink-0 gap-1 bg-wine-50 px-3 text-xs dark:bg-night-line" @click="c.clear()">{{ c.label }}<Icon name="x" :size="14" /></button>
          <button class="h-8 shrink-0 px-2 text-xs font-semibold text-wine-700 dark:text-wine-300" @click="resetFilters">Сбросить всё</button>
        </div>

        <AccessBanner class="mx-4 mb-3 lg:mx-0" />
        <p v-if="error" class="mx-4 rounded-2xl bg-wine-50 p-4 text-sm text-wine-800 dark:bg-night-card dark:text-wine-100 lg:mx-0">{{ error }}</p>

        <div class="grid grid-cols-2 gap-3 px-4 sm:grid-cols-3 sm:gap-4 lg:px-0 xl:grid-cols-4">
          <ProductCard v-for="p in items" :key="p.id" :product="p" />
          <template v-if="loading && !items.length">
            <div v-for="i in 8" :key="i" class="card aspect-[4/7] animate-pulse bg-wine-50/60 dark:bg-night-card" />
          </template>
        </div>
        <div ref="sentinel" class="h-8" />
        <p v-if="loading && items.length" class="pb-4 text-center text-sm muted">Загружаем…</p>
        <p v-else-if="items.length && items.length >= total" class="pb-4 text-center text-xs muted">Показаны все {{ total }} позиций</p>
        <div v-if="closed" class="mx-4 card px-6 py-14 text-center lg:mx-0">
          <Icon name="calendar" :size="40" class="mx-auto text-wine-300" />
          <p class="mt-3 font-semibold">Предзаказ закрыт</p>
          <p class="mt-1 text-sm muted">Сейчас можно заказать из актуального прайса</p>
          <RouterLink to="/catalog" class="btn-primary mx-auto mt-5 w-fit">Открыть прайс</RouterLink>
        </div>
        <div v-else-if="!loading && !items.length && !error && f.flag === 'mine'" class="px-6 py-16 text-center">
          <Icon name="history" :size="40" class="mx-auto text-wine-300" />
          <p class="mt-3 font-semibold">{{ f.q || f.category || activeFilters ? 'Ничего не найдено' : 'Здесь появится то, что вы заказывали' }}</p>
          <p class="mt-1 text-sm muted">{{ pre ? 'Позиции из ваших прошлых заказов' : 'Позиции из прошлых заказов, которые есть в актуальном прайсе' }}</p>
          <button class="btn-ghost mx-auto mt-4" @click="f.flag = ''">Показать всё</button>
        </div>
        <div v-else-if="!loading && !items.length && !error" class="px-6 py-16 text-center">
          <Icon :name="itemIcon" :size="40" class="mx-auto text-wine-300" />
          <p class="mt-3 font-semibold">Ничего не найдено</p>
          <template v-if="pre">
            <p class="mt-1 text-sm muted">Нет в каталоге — закажем. Опишите позицию, менеджер найдёт и назовёт цену.</p>
            <button class="btn-primary mx-auto mt-4" @click="openCustom(f.q)"><Icon name="plus" :size="18" />{{ f.q.trim() ? 'Заказать как свою позицию' : 'Своя позиция' }}</button>
          </template>
          <p v-else class="mt-1 text-sm muted">{{ info.info?.price ? 'Попробуйте изменить запрос или фильтры' : 'Прайс ещё не опубликован' }}</p>
          <button v-if="activeFilters || f.q || f.category" class="btn-ghost mx-auto mt-4" @click="resetFilters(); f.q = ''; f.category = null">Сбросить всё</button>
        </div>
      </section>
    </div>

    <CustomItemSheet v-if="pre" :open="custom.open" :initial="custom.initial" @close="custom.open = false" />
    <Transition name="fade">
      <button v-if="showTop" class="hide-on-kb fixed right-4 z-30 grid h-11 w-11 place-items-center rounded-full bg-white text-wine-800 shadow-lift dark:bg-night-card dark:text-wine-100"
        :style="{ bottom: 'calc(var(--nav-h) + var(--safe-bottom) + 16px)' }" aria-label="Наверх" @click="toTop">
        <Icon name="back" :size="20" class="rotate-90" />
      </button>
    </Transition>

    <BottomSheet :open="showFilters" title="Фильтры" @close="showFilters = false">
      <div class="space-y-6">
        <div v-if="facets?.price">
          <h3 class="mb-2 text-sm font-semibold">{{ vocab.price_per_unit }}, ₽</h3>
          <div class="flex gap-3">
            <input v-model.number="f.price_min" type="number" inputmode="decimal" :placeholder="`от ${Math.floor(facets.price.min)}`" class="input" />
            <input v-model.number="f.price_max" type="number" inputmode="decimal" :placeholder="`до ${Math.ceil(facets.price.max)}`" class="input" />
          </div>
        </div>
        <div v-for="g in filterGroups" :key="g.key">
          <h3 class="mb-2 text-sm font-semibold">{{ g.title }}</h3>
          <div class="flex flex-wrap gap-2">
            <button v-for="v in g.values" :key="v" class="chip" :class="{ 'chip-active': f[g.key].includes(v) }"
              @click="toggle(f[g.key], v)">{{ g.label(v) }}</button>
          </div>
        </div>
        <div class="flex gap-3 pt-2">
          <button class="btn-ghost flex-1" @click="resetFilters">Сбросить</button>
          <button class="btn-primary flex-1" @click="showFilters = false">Показать {{ total }}</button>
        </div>
      </div>
    </BottomSheet>
  </main>
</template>
