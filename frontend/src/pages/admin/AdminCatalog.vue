<script setup lang="ts">
import { MAX_DEPTH, flatten, height, subtreeIds } from '@/api/catTree'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { upload } from '@/api/client'
import PhotoPicker from '@/components/admin/PhotoPicker.vue'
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
onMounted(async () => { await load(); loadCats(); backToLast() })
// Вернулись из карточки — прокрутить к ней (догружая список), а не к началу
async function backToLast() {
  const id = Number(sessionStorage.getItem('admin:catalog:last') || 0)
  if (!id) return
  for (let n = 0; n < 8 && !items.value.some((x) => x.id === id) && items.value.length < total.value; n++) await load(true)
  await new Promise((r) => requestAnimationFrame(r))
  document.querySelector(`[data-card="${id}"]`)?.scrollIntoView({ block: 'center' })
}

// Карточка открывается с тем же поиском и фильтром — в ней работают «назад» и «следующая»
const ctxQuery = computed(() => ({ q: f.q || undefined, category: f.category || undefined, state: f.state !== 'price' ? f.state : undefined }))
const cardTo = (id: number) => ({ path: `/admin/catalog/${id}`, query: ctxQuery.value })

// ---- фото прямо из списка: на одну карточку (значок камеры) или одно фото на несколько выбранных
const picker = ref<InstanceType<typeof PhotoPicker> | null>(null)
const selecting = ref(false)
const selected = ref<number[]>([])
const target = ref<number[]>([])
// Очередь загрузок: можно ставить фото подряд на разные карточки, не дожидаясь предыдущего.
// У каждой карточки — свой процент; кнопки камеры не блокируются (раньше нажатие на заблокированную
// кнопку на телефоне открывало карточку, и казалось, что быстрая загрузка не работает).
interface Job { key: number; ids: number[]; files: File[]; fx: number; fy: number; pct: number; state: 'wait' | 'send' | 'proc' }
const jobs = ref<Job[]>([])
let jobSeq = 0
const uploading = computed(() => jobs.value.length > 0)
function jobOf(id: number) { return jobs.value.find((j) => j.ids.includes(id)) }
const flash = ref('')
function toggleSel(id: number) { const i = selected.value.indexOf(id); i >= 0 ? selected.value.splice(i, 1) : selected.value.push(id) }
function stopSelecting() { selecting.value = false; selected.value = [] }
function photoFor(ids: number[], camera = false) {
  target.value = [...ids]; flash.value = ''
  camera ? picker.value?.camera() : picker.value?.gallery()
}
function uploadPicked(files: File[], fx: number, fy: number) {
  const ids = target.value
  if (!ids.length) return
  error.value = ''
  jobs.value.push({ key: ++jobSeq, ids: [...ids], files, fx, fy, pct: 0, state: 'wait' })
  if (ids.length > 1) stopSelecting()
  runJobs()
}
let running = 0
const PARALLEL = 2
async function runJobs() {
  while (running < PARALLEL) {
    const job = jobs.value.find((j) => j.state === 'wait')
    if (!job) return
    running++
    sendJob(job).finally(() => { running--; runJobs() })
  }
}
async function sendJob(job: Job) {
  job.state = 'send'
  const ids = job.ids
  try {
    const fd = new FormData()
    for (const file of job.files) fd.append('files', file)
    fd.append('focus_x', String(job.fx)); fd.append('focus_y', String(job.fy))
    fd.append('main', 'true')  // из списка — замена: новое фото становится главным
    fd.append('family', 'true')  // и тот же сорт другой длины/линейки без своего фото получит это фото
    let path = `/admin/catalog/products/${ids[0]}/images`
    if (ids.length > 1) { path = '/admin/catalog/images/bulk'; fd.append('product_ids', ids.join(',')) }
    const j = await upload<{ also_ids?: number[] }>(path, fd, { staff: true, onProgress: (p) => { job.pct = p; if (p >= 100) job.state = 'proc' } })
    const extra: number[] = j?.also_ids ?? []
    flash.value = ids.length > 1 ? `Фото поставлено на ${ids.length} карточек`
      : 'Фото загружено' + (extra.length ? ` — и ещё на ${extra.length} ${extra.length === 1 ? 'карточку' : 'карточки'} того же сорта без своего фото` : '')
    await refresh([...ids, ...extra])
  } catch (e) {
    const name = items.value.find((x) => x.id === ids[0])?.title
    error.value = (name && ids.length === 1 ? `«${name}»: ` : '') + (e as Error).message
  } finally {
    jobs.value = jobs.value.filter((x) => x.key !== job.key)
  }
}
/** Обновить карточки на месте: список не перезагружается и не прыгает в начало */
async function refresh(ids: number[]) {
  for (const id of ids) {
    const i = items.value.findIndex((x) => x.id === id)
    if (i < 0) continue
    try {
      const d = await adminApi<Row>(`/admin/catalog/products/${id}`)
      items.value[i] = { ...items.value[i], image: d.image, photos: d.photos }
    } catch { /* карточка обновится при следующей загрузке списка */ }
  }
  nophoto.value = Math.max(0, nophoto.value - ids.length)
}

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
    <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
      <p class="text-sm muted">{{ total }} карточек</p>
      <button v-if="!selecting" class="btn-ghost h-9 text-sm" @click="selecting = true"><Icon name="camera" :size="16" />Одно фото на несколько</button>
    </div>
    <div v-if="selecting" class="sticky top-2 z-20 mt-2 flex flex-wrap items-center gap-2 rounded-2xl bg-wine-800 p-2 pl-4 text-sm text-white shadow-lift">
      <span class="min-w-0 flex-1">{{ selected.length ? `Выбрано: ${selected.length}` : 'Отметьте карточки' }}</span>
      <button class="grid h-9 w-9 place-items-center rounded-full bg-white/15" aria-label="Отмена" @click="stopSelecting"><Icon name="x" :size="16" /></button>
      <button class="btn h-9 bg-white px-3 text-sm text-wine-800 sm:hidden" :disabled="!selected.length" @click="photoFor(selected, true)"><Icon name="camera" :size="16" /></button>
      <button class="btn h-9 bg-white px-3 text-sm text-wine-800" :disabled="!selected.length" @click="photoFor(selected)">Фото</button>
    </div>
    <PhotoPicker ref="picker" :multiple="false" :title="target.length > 1 ? `Фото для ${target.length} карточек` : 'Кадр для карточки'" @pick="uploadPicked" />
    <p v-if="uploading" class="mt-3 flex items-center gap-2 text-sm font-medium text-wine-800 dark:text-wine-100">
      <span class="h-4 w-4 animate-spin rounded-full border-2 border-wine-300 border-t-wine-700" />
      Загружаем фото: {{ jobs.length }} {{ jobs.length === 1 ? 'файл' : jobs.length < 5 ? 'файла' : 'файлов' }}. Можно продолжать — следующие встанут в очередь.</p>
    <p v-if="flash" class="mt-3 rounded-2xl bg-emerald-50 p-3 text-sm font-medium text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">{{ flash }}</p>
    <p v-if="error" class="card mt-3 p-4 text-sm">{{ error }}</p>

    <div class="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-6">
      <RouterLink v-for="p in items" :key="p.id" :to="cardTo(p.id)" :data-card="p.id" class="card group relative flex flex-col overflow-hidden transition hover:shadow-lift"
        :class="[p.hidden ? 'opacity-60' : '', selecting && selected.includes(p.id) ? 'ring-4 ring-wine-600' : '']">
        <!-- в режиме выбора нажатие отмечает карточку, а не открывает её -->
        <button v-if="selecting" type="button" class="absolute inset-0 z-10" :aria-label="`Выбрать «${p.title}»`" @click.prevent.stop="toggleSel(p.id)" />
        <div class="relative aspect-[4/5] w-full shrink-0 overflow-hidden bg-wine-50 dark:bg-night-line">
          <img v-if="p.image" :src="p.image.thumb" :alt="p.title" class="absolute inset-0 h-full w-full object-cover" loading="lazy" />
          <span v-if="!p.photos" class="absolute left-2 top-2 rounded-full bg-amber-400/95 px-2 py-0.5 text-[10px] font-bold text-amber-950">фото вида</span>
          <span v-if="p.hidden" class="absolute right-2 top-2 rounded-full bg-stone-800/80 px-2 py-0.5 text-[10px] font-bold text-white">скрыт</span>
          <span v-else-if="!p.in_price" class="absolute right-2 top-2 rounded-full bg-stone-500/80 px-2 py-0.5 text-[10px] font-bold text-white">нет в прайсе</span>
          <span v-if="selecting" class="absolute bottom-2 right-2 grid h-8 w-8 place-items-center rounded-full border-2 border-white shadow"
            :class="selected.includes(p.id) ? 'bg-wine-700 text-white' : 'bg-white/70'"><Icon v-if="selected.includes(p.id)" name="check" :size="16" /></span>
          <button v-else type="button" class="absolute bottom-2 right-2 grid h-10 w-10 place-items-center rounded-full bg-white/95 text-wine-800 shadow transition hover:scale-105"
            :title="p.photos ? 'Заменить фото' : 'Загрузить фото'" @click.prevent.stop="photoFor([p.id])"><Icon name="camera" :size="18" /></button>
          <!-- загрузка этой карточки: процент отправки, потом обработка на сервере -->
          <div v-if="jobOf(p.id)" class="pointer-events-none absolute inset-0 grid place-items-center bg-wine-950/55 text-white">
            <div class="text-center">
              <p class="text-2xl font-bold tabular-nums">{{ jobOf(p.id)!.state === 'wait' ? '…' : jobOf(p.id)!.state === 'proc' ? '' : jobOf(p.id)!.pct + '%' }}</p>
              <p class="text-xs font-semibold">{{ jobOf(p.id)!.state === 'wait' ? 'в очереди' : jobOf(p.id)!.state === 'proc' ? 'обработка…' : 'загрузка' }}</p>
            </div>
            <span class="absolute inset-x-0 bottom-0 h-1.5 bg-white/25"><span class="block h-full bg-white transition-all" :style="{ width: (jobOf(p.id)!.state === 'proc' ? 100 : jobOf(p.id)!.pct) + '%' }" /></span>
          </div>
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
