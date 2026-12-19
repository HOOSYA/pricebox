<script setup lang="ts">
import { MAX_DEPTH, flatten, height, subtreeIds } from '@/api/catTree'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { adminApi } from '@/api/admin'
import { addPhotoJob, jobFor, onPhotoDone, photoJobs, retryPhotoJob } from '@/composables/photoQueue'
import PhotoProgress from '@/components/admin/PhotoProgress.vue'
import PhotoFromCard from '@/components/admin/PhotoFromCard.vue'
import PhotoPicker from '@/components/admin/PhotoPicker.vue'
import { money } from '@/api/format'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'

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
// Загрузка — через общую очередь (composables/photoQueue): фото хранится в памяти телефона, пока сервер его не
// принял; при обрыве связи повторяется само, при ошибке — кнопка «Повторить». Камеры не блокируются.
const flash = ref('')
const fromCard = ref(false)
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
  const title = ids.length > 1 ? `${ids.length} карточек` : items.value.find((x) => x.id === ids[0])?.title || 'Карточка'
  addPhotoJob({ ids, title, files, fx, fy, fromList: true })
  if (ids.length > 1) stopSelecting()
}
const stuck = computed(() => photoJobs.filter((j) => j.state === 'fail' || j.state === 'retry'))
const offDone = onPhotoDone((job, res) => {
  const extra: number[] = res?.also_ids ?? []
  refresh([...job.ids, ...extra])
})
onBeforeUnmount(offDone)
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
  try { cats.value = await adminApi<Cat[]>(`/admin/catalog/categories/${c.id}`, { method: 'DELETE' }); editCat.value = null } catch (e) { catMsg.value = (e as Error).message }
}
</script>

<template>
  <div class="flex items-center justify-between gap-3 lg:items-end">
    <div class="min-w-0">
      <h1 class="h-serif text-3xl">Каталог</h1>
      <p class="mt-1 hidden text-sm muted lg:block">Карточки, фото и категории. Ваши правки сохраняются при загрузке нового прайса, а исправленная категория запоминается для сорта.</p>
    </div>
    <a href="/catalog" target="_blank" class="btn-ghost h-10 shrink-0 text-sm" title="Как видят клиенты"><Icon name="grid" :size="16" /><span class="max-lg:hidden">Как видят клиенты</span><span class="lg:hidden">Витрина</span></a>
  </div>

  <!-- вкладки: на телефоне — переключатель на всю ширину -->
  <div class="mt-4 grid grid-cols-2 gap-1 rounded-2xl bg-wine-50 p-1 dark:bg-night-line lg:inline-grid lg:w-auto">
    <button v-for="t in ([['products', 'Карточки'], ['categories', 'Категории']] as const)" :key="t[0]" class="h-9 rounded-xl px-5 text-sm font-semibold transition"
      :class="tab === t[0] ? 'bg-white text-wine-800 shadow-sm dark:bg-night-card dark:text-wine-100' : 'muted'" @click="tab = t[0]">{{ t[1] }}</button>
  </div>

  <template v-if="tab === 'products'">
    <label class="relative mt-3 block lg:max-w-xl">
      <Icon name="search" :size="18" class="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 muted" />
      <input v-model="f.q" type="search" class="input h-11 pl-11" placeholder="Название, сорт, страна…" />
    </label>
    <!-- категория — первым «чипом» в той же строке, что и фильтры -->
    <div class="no-scrollbar -mx-4 mt-2 flex gap-2 overflow-x-auto px-4 lg:mx-0 lg:flex-wrap lg:px-0">
      <label class="chip relative h-8 max-w-[11rem] shrink-0 gap-1 px-3 text-xs" :class="f.category ? 'chip-active' : ''">
        <span class="truncate">{{ f.category ? catName(f.category) : 'Все категории' }}</span><Icon name="chevron" :size="14" class="shrink-0 rotate-90" />
        <select v-model.number="f.category" class="absolute inset-0 cursor-pointer opacity-0" aria-label="Категория">
          <option :value="0">Все категории</option>
          <option v-for="x in tree" :key="x.c.id" :value="x.c.id">{{ '— '.repeat(x.depth) }}{{ x.c.name }} ({{ x.c.count }})</option>
        </select>
      </label>
      <button v-for="s in STATES" :key="s.k" class="chip h-8 shrink-0 px-3 text-xs" :class="f.state === s.k ? 'chip-active' : ''" @click="f.state = s.k">
        {{ s.l }}<span v-if="s.k === 'nophoto' && nophoto" class="rounded-full bg-amber-400 px-1.5 text-[10px] font-bold text-amber-950">{{ nophoto }}</span>
      </button>
    </div>
    <div class="mt-2 flex items-center justify-between gap-2">
      <p class="text-sm muted">{{ total }} карточек</p>
      <button v-if="!selecting" class="-mr-2 inline-flex h-9 items-center gap-1.5 rounded-xl px-2 text-sm font-semibold text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line"
        title="Одно фото на несколько карточек" @click="selecting = true"><Icon name="camera" :size="16" />Фото на несколько</button>
    </div>
    <div v-if="selecting" class="sticky top-2 z-20 mt-2 flex flex-wrap items-center gap-2 rounded-2xl bg-wine-800 p-2 pl-4 text-sm text-white shadow-lift">
      <span class="min-w-0 flex-1">{{ selected.length ? `Выбрано: ${selected.length}` : 'Отметьте карточки' }}</span>
      <button class="grid h-9 w-9 place-items-center rounded-full bg-white/15" aria-label="Отмена" @click="stopSelecting"><Icon name="x" :size="16" /></button>
      <button class="btn h-9 bg-white px-3 text-sm text-wine-800 sm:hidden" :disabled="!selected.length" @click="photoFor(selected, true)"><Icon name="camera" :size="16" /></button>
      <button class="btn h-9 bg-white px-3 text-sm text-wine-800" :disabled="!selected.length" @click="photoFor(selected)">Фото</button>
      <button class="btn h-9 bg-white/15 px-3 text-sm text-white" :disabled="!selected.length" @click="fromCard = true"><Icon name="image" :size="16" />Из карточки</button>
    </div>
    <PhotoFromCard :open="fromCard" :to="selected" @close="fromCard = false" @done="(ids) => { refresh(ids); stopSelecting(); flash = `Фото поставлено на ${ids.length} ${ids.length === 1 ? 'карточку' : 'карточки'}` }" />
    <PhotoPicker ref="picker" :multiple="false" :title="target.length > 1 ? `Фото для ${target.length} карточек` : 'Кадр для карточки'" @pick="uploadPicked" />
    <div v-if="stuck.length" class="mt-3 flex items-center gap-2 rounded-2xl bg-amber-50 py-1.5 pl-3 pr-1.5 text-sm font-medium text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
      <Icon :name="stuck.some((j) => j.state === 'fail') ? 'alert' : 'wifi-off'" :size="16" class="shrink-0" />
      <span class="min-w-0 flex-1 truncate">Не загружено фото: {{ stuck.length }}</span>
      <button class="h-8 shrink-0 rounded-xl bg-amber-900/10 px-3 text-xs font-semibold dark:bg-white/10" @click="stuck.forEach(retryPhotoJob)">Повторить</button>
    </div>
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
          <!-- загрузка этой карточки: только шкала и процент -->
          <PhotoProgress v-if="jobFor(p.id)" :job="jobFor(p.id)!" />
        </div>
        <div class="flex flex-1 flex-col p-2.5 sm:p-3">
          <p class="line-clamp-2 text-sm font-semibold leading-tight sm:min-h-[2.5em]">{{ p.title }}</p>
          <p class="mt-1 truncate text-[11px] muted max-sm:hidden">{{ p.category_ids.map(catName).filter(Boolean).join(', ') || 'без категории' }}</p>
          <p class="mt-auto pt-1 text-sm font-bold tabular-nums">{{ p.price != null ? money(p.price) : '—' }}</p>
        </div>
      </RouterLink>
    </div>
    <button v-if="items.length < total" class="btn-ghost mx-auto mt-4 flex" :disabled="loading" @click="load(true)">Показать ещё</button>
  </template>

  <section v-else class="mt-4 max-w-3xl">
    <div class="flex items-center justify-between gap-3">
      <p class="min-w-0 text-sm muted"><span class="lg:hidden">Нажмите на категорию, чтобы изменить</span><span class="max-lg:hidden">Порядок — как в каталоге. По ключевым словам новые позиции попадают в категорию сами.</span></p>
      <button class="btn-primary h-10 shrink-0 text-sm" @click="openCat()"><Icon name="plus" :size="16" />Категория</button>
    </div>
    <p v-if="catMsg && !editCat" class="mt-3 text-sm text-red-700 dark:text-red-300">{{ catMsg }}</p>
    <ul class="card mt-3 divide-y divide-wine-50 overflow-hidden dark:divide-night-line">
      <li v-for="x in tree" :key="x.c.id" class="flex items-center" :class="x.c.is_active ? '' : 'opacity-50'">
        <button type="button" class="flex min-h-11 min-w-0 flex-1 items-center gap-2 py-2 pr-2 text-left hover:bg-wine-50/60 dark:hover:bg-night-line/60"
          :style="{ paddingLeft: `${16 + x.depth * 16}px` }" @click="openCat(x.c)">
          <span v-if="x.depth" class="h-3 w-2.5 shrink-0 -translate-y-1 rounded-bl border-b border-l border-wine-200 dark:border-night-line" />
          <span class="min-w-0 flex-1 truncate" :class="x.depth ? 'text-sm' : 'font-semibold'">{{ x.c.name }}</span>
          <span class="shrink-0 text-xs tabular-nums muted">{{ x.c.count }}</span>
        </button>
        <button v-if="x.depth < MAX_DEPTH - 1" class="mr-1 grid h-10 w-10 shrink-0 place-items-center rounded-full text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line"
          :aria-label="`Подкатегория в «${x.c.name}»`" title="Добавить подкатегорию" @click="openCat(undefined, x.c.id)"><Icon name="plus" :size="16" /></button>
        <span v-else class="mr-1 w-10 shrink-0" />
      </li>
    </ul>

    <BottomSheet :open="!!editCat" :title="editCat?.id ? 'Категория' : 'Новая категория'" @close="editCat = null; catMsg = ''">
      <form v-if="editCat" class="space-y-3" @submit.prevent="saveCat">
        <label class="block"><span class="mb-1 block text-xs font-semibold muted">Название</span>
          <input v-model="editCat.name" class="input h-11" required maxlength="120" /></label>
        <label class="block"><span class="mb-1 block text-xs font-semibold muted">Где находится</span>
          <select v-model="editCat.parent_id" class="input h-11">
            <option :value="null">Верхний уровень</option>
            <option v-for="x in parentOptions" :key="x.c.id" :value="x.c.id">Внутри «{{ x.path.join(' › ') }}»</option>
          </select></label>
        <label class="block"><span class="mb-1 block text-xs font-semibold muted">Ключевые слова — по ним новые позиции попадают сюда сами</span>
          <input v-model="editCat.keywordsText" class="input h-11" placeholder="через запятую: роз, rose" /></label>
        <div class="flex items-center gap-3">
          <label class="flex flex-1 items-center gap-2 text-sm"><input v-model="editCat.is_active" type="checkbox" class="h-5 w-5 accent-wine-700" />Показывать в каталоге</label>
          <label class="flex items-center gap-2 text-sm muted">Порядок<input v-model.number="editCat.sort" type="number" class="input h-10 w-20 text-center" /></label>
        </div>
        <p v-if="catMsg" class="text-sm text-red-700 dark:text-red-300">{{ catMsg }}</p>
        <div class="flex gap-2 pt-1">
          <button v-if="editCat.id" type="button" class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl text-red-600 hover:bg-red-50 dark:hover:bg-red-900/20"
            aria-label="Удалить категорию" title="Удалить категорию" @click="delCat(editCat as Cat)"><Icon name="trash" :size="18" /></button>
          <button type="button" class="btn-ghost h-11 flex-1" @click="editCat = null; catMsg = ''">Отмена</button>
          <button class="btn-primary h-11 flex-1">Сохранить</button>
        </div>
      </form>
    </BottomSheet>
  </section>
</template>
