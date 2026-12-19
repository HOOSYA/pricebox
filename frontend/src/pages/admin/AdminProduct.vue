<script setup lang="ts">
import BackButton from '@/components/BackButton.vue'
import { useInfo } from '@/stores/info'
import { flatten } from '@/api/catTree'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { adminApi } from '@/api/admin'
import { addPhotoJob, onPhotoDone, photoJobs, type PhotoJob } from '@/composables/photoQueue'
import PhotoProgress from '@/components/admin/PhotoProgress.vue'
import PhotoFromCard from '@/components/admin/PhotoFromCard.vue'
import { dateTime, money, perUnit, vocab } from '@/api/format'
import Icon from '@/components/Icon.vue'
import PhotoPicker from '@/components/admin/PhotoPicker.vue'

interface Img { id: number; thumb: string; card: string; full: string; is_main: boolean; placeholder: boolean; credit: string | null }
interface P {
  id: number; title: string; kind: string | null; variety: string | null; country: string | null; color: string | null
  stem_length_cm: number | null; pack_qty: number | null; price_unit: string; description: string | null
  aliases: string[]; attributes: Record<string, string>; category_ids: number[]; hidden: boolean; is_active: boolean; no_preorder?: boolean
  in_price: boolean; price: number | null; price_per_stem: number | null; locked_fields: string[]; images: Img[]
  first_seen_at: string; updated_at: string
  price_item: { raw_name: string; supplier_code: string | null; pack_qty: number | null; price_unit: string; price_per_stem: number | null; price_per_pack: number | null } | null
  price_history: { at: string; file: string; price_per_stem: number | null; pack: number | null }[]
  match_keys: string[]
  family: { id: number; title: string; stem_length_cm: number | null; photos: number; same_photo: boolean }[]
}
interface Cat { id: number; name: string; parent_id: number | null }

const info = useInfo()
const props = defineProps<{ id: string }>()
const p = ref<P | null>(null)
const cats = ref<Cat[]>([])
const error = ref('')
const flash = ref('')
const busy = ref(false)
const form = reactive({ title: '', kind: '', variety: '', country: '', color: '', stem_length_cm: '' as string | number, pack_qty: '' as string | number,
  price_unit: 'stem', description: '', category_ids: [] as number[], aliases: [] as string[], attrs: [] as { k: string; v: string }[] })
const aliasInput = ref('')

function fill(x: P) {
  p.value = x
  Object.assign(form, {
    title: x.title, kind: x.kind ?? '', variety: x.variety ?? '', country: x.country ?? '', color: x.color ?? '',
    stem_length_cm: x.stem_length_cm ?? '', pack_qty: x.pack_qty ?? '', price_unit: x.price_unit, description: x.description ?? '',
    category_ids: [...x.category_ids], aliases: [...x.aliases], attrs: Object.entries(x.attributes).map(([k, v]) => ({ k, v: String(v) })),
  })
}
async function load() {
  try { fill(await adminApi<P>(`/admin/catalog/products/${props.id}`)) } catch (e) { error.value = (e as Error).message }
}
onMounted(async () => { load(); loadNav(); cats.value = await adminApi<Cat[]>('/admin/catalog/categories') })
watch(() => props.id, () => { flash.value = ''; error.value = ''; load(); loadNav() })
// каталог при возврате прокрутит к последней открытой карточке
watch(() => props.id, (id) => sessionStorage.setItem('admin:catalog:last', String(id)), { immediate: true })

// Список, из которого открыта карточка (поиск, категория, фильтр) — «назад» и «следующая» работают по нему
const route = useRoute()
const ctx = computed(() => {
  const q: Record<string, string> = {}
  for (const k of ['q', 'category', 'state']) if (route.query[k]) q[k] = String(route.query[k])
  return q
})
const backTo = computed(() => ({ path: '/admin/catalog', query: ctx.value }))
const nav = ref<{ next: number | null; prev: number | null; position: number; total: number } | null>(null)
async function loadNav() {
  try { nav.value = await adminApi(`/admin/catalog/products/${props.id}/nav`, { query: ctx.value }) } catch { nav.value = null }
}
const cardTo = (id: number) => ({ path: `/admin/catalog/${id}`, query: ctx.value })

async function call(fn: () => Promise<P>, ok?: string) {
  busy.value = true; error.value = ''; flash.value = ''
  try { fill(await fn()); if (ok) flash.value = ok } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const num = (v: string | number) => (v === '' || v == null ? 0 : Number(v))
const save = () => call(() => adminApi<P>(`/admin/catalog/products/${props.id}`, { method: 'PATCH', body: {
  title: form.title, kind: form.kind, variety: form.variety, country: form.country, color: form.color,
  stem_length_cm: num(form.stem_length_cm), pack_qty: num(form.pack_qty), price_unit: form.price_unit, description: form.description,
  aliases: form.aliases, category_ids: form.category_ids,
  attributes: Object.fromEntries(form.attrs.filter((a) => a.k.trim() && a.v.trim()).map((a) => [a.k.trim(), a.v.trim()])),
} }), 'Сохранено')
const setPreorder = (on: boolean) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}`, { method: 'PATCH', body: { no_preorder: !on } }), on ? 'Карточка есть в предзаказе' : 'Карточка убрана из предзаказа')
const setHidden = (h: boolean) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}`, { method: 'PATCH', body: { hidden: h } }), h ? 'Карточка скрыта из каталога' : 'Карточка снова видна')
const unlock = (f: string) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}`, { method: 'PATCH', body: { unlock: [f] } }), 'Поле снова обновляется из прайса')
function addAlias() { const v = aliasInput.value.trim(); if (v && !form.aliases.includes(v)) form.aliases.push(v); aliasInput.value = '' }
function addCat(e: Event) {
  const el = e.target as HTMLSelectElement
  const id = Number(el.value)
  if (id && !form.category_ids.includes(id)) form.category_ids.push(id)
  el.value = ''
}
const catPath = (id: number) => catTree.value.find((x) => x.c.id === id)?.path.join(' › ') ?? '…'
function toggleCat(id: number) { const i = form.category_ids.indexOf(id); i >= 0 ? form.category_ids.splice(i, 1) : form.category_ids.push(id) }
const catTree = computed(() => flatten(cats.value))
const LOCK_LABEL = computed<Record<string, string>>(() => ({ title: 'название', kind: vocab.value.kind.toLowerCase(),
  variety: vocab.value.variety_short.toLowerCase(), country: 'страна', color: 'цвет', stem_length_cm: 'длина',
  pack_qty: vocab.value.pack_qty_short.toLowerCase(), price_unit: 'единица', description: 'описание', categories: 'категории', images: 'фото' }))

// ---------- фото
const picker = ref<InstanceType<typeof PhotoPicker> | null>(null)
// «То же фото» для родственных карточек (тот же сорт другой длины): по умолчанию — тем, у кого своего фото нет
const also = ref<number[]>([])
watch(() => p.value?.id, () => { also.value = (p.value?.family ?? []).filter((x) => !x.photos).map((x) => x.id) })
const famLabel = (x: P['family'][number]) => x.stem_length_cm ? `${x.stem_length_cm} см` : x.title
function toggleAlso(id: number) { const i = also.value.indexOf(id); i >= 0 ? also.value.splice(i, 1) : also.value.push(id) }
// Загрузка — через общую очередь: фото не пропадёт при обрыве связи, повторится само или по кнопке
const myJobs = computed(() => photoJobs.filter((j) => j.ids[0] === Number(props.id) && j.ids.length === 1))
function upload(files: File[], fx: number, fy: number) {
  error.value = ''; flash.value = ''
  addPhotoJob({ ids: [Number(props.id)], title: p.value?.title || 'Карточка', files, fx, fy, also: [...also.value] })
}
const previews = new WeakMap<object, string>()
function previewOf(j: PhotoJob) {
  const f = j.files[0]
  if (!f) return ''
  let u = previews.get(f.blob)
  if (!u) { u = URL.createObjectURL(f.blob); previews.set(f.blob, u) }
  return u
}
const fromCard = ref(false)
async function reloadAfterCopy() {
  try { fill(await adminApi<P>(`/admin/catalog/products/${props.id}`)); flash.value = 'Фото поставлено'; loadNav() } catch (e) { error.value = (e as Error).message }
}
const offDone = onPhotoDone((job, res) => {
  if (job.ids[0] === Number(props.id) && res?.id === Number(props.id)) { fill(res); loadNav() }
})
onBeforeUnmount(offDone)
const setMain = (i: Img) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}/images/${i.id}`, { method: 'PATCH', body: { main: true } }), 'Главное фото изменено')
const delImg = (i: Img) => confirm('Удалить фото?') && call(() => adminApi<P>(`/admin/catalog/products/${props.id}/images/${i.id}`, { method: 'DELETE' }), 'Фото удалено')
const UNIT = computed(() => vocab.value.units)
</script>

<template>
  <div class="flex items-center justify-between gap-2">
    <BackButton :to="backTo" direct>Каталог<template v-if="ctx.q">: «{{ ctx.q }}»</template></BackButton>
    <div v-if="nav && nav.total" class="flex items-center gap-1">
      <RouterLink v-if="nav.prev" :to="cardTo(nav.prev)" class="grid h-9 w-9 place-items-center rounded-full bg-white shadow-card dark:bg-night-card" aria-label="Предыдущая карточка"><Icon name="back" :size="16" /></RouterLink>
      <span class="px-1 text-xs tabular-nums muted">{{ Math.min(nav.position, nav.total) }} из {{ nav.total }}</span>
      <RouterLink v-if="nav.next" :to="cardTo(nav.next)" class="grid h-9 w-9 place-items-center rounded-full bg-white shadow-card dark:bg-night-card" aria-label="Следующая карточка"><Icon name="chevron" :size="16" /></RouterLink>
    </div>
  </div>
  <p v-if="error" class="mt-3 rounded-2xl bg-wine-50 p-3 text-sm font-medium text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>
  <p v-if="flash" class="mt-3 rounded-2xl bg-emerald-50 p-3 text-sm font-medium text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">{{ flash }}</p>

  <template v-if="p">
    <header class="mt-3 flex flex-wrap items-center gap-3">
      <h1 class="h-serif text-3xl">{{ p.title }}</h1>
      <span v-if="p.hidden" class="rounded-full bg-stone-200 px-3 py-1 text-xs font-semibold text-stone-700 dark:bg-stone-800 dark:text-stone-200">Скрыт</span>
      <span v-else-if="p.in_price" class="rounded-full bg-emerald-100 px-3 py-1 text-xs font-semibold text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200">В каталоге</span>
      <span v-else class="rounded-full bg-stone-200 px-3 py-1 text-xs font-semibold text-stone-700 dark:bg-stone-800 dark:text-stone-200">Нет в текущем прайсе</span>
    </header>
    <p class="mt-1 text-sm muted">Обновлено {{ dateTime(p.updated_at) }} · впервые в прайсе {{ dateTime(p.first_seen_at) }}</p>

    <div class="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_400px]">
      <div class="min-w-0 space-y-4">
        <!-- Фото -->
        <section class="card p-5">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0 flex-1"><p class="font-semibold">Фотографии</p><p class="text-xs muted max-sm:hidden">Кадрируются в 4:5, сжимаются в WebP. Первое своё фото заменяет фото вида.</p></div>
            <div class="flex w-full gap-2 sm:w-auto">
              <!-- На телефоне «Снять фото» сразу открывает камеру -->
              <button class="btn-primary h-11 flex-1 whitespace-nowrap px-3 text-sm sm:hidden" :disabled="busy" @click="picker?.camera()"><Icon name="camera" :size="16" />Снять фото</button>
              <button class="btn h-11 flex-1 whitespace-nowrap bg-wine-50 px-3 text-sm sm:px-5 text-wine-800 dark:bg-night-line dark:text-wine-100 sm:btn-primary sm:h-10 sm:flex-none" :disabled="busy" @click="picker?.gallery()">
                <span class="sm:hidden">Из галереи</span><span class="hidden items-center gap-2 sm:inline-flex"><Icon name="plus" :size="16" />Загрузить</span></button>
            </div>
            <PhotoPicker ref="picker" :busy="busy" @pick="upload">
              <p v-if="also.length" class="mb-3 rounded-2xl bg-emerald-50 px-3 py-2 text-sm text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">
                Это же фото получат: {{ p.family.filter((x) => also.includes(x.id)).map(famLabel).join(', ') }}</p>
            </PhotoPicker>
          </div>
          <button type="button" class="mt-3 inline-flex h-9 items-center gap-1.5 rounded-xl px-2 text-sm font-semibold text-wine-700 hover:bg-wine-50 dark:text-wine-200 dark:hover:bg-night-line" @click="fromCard = true">
            <Icon name="image" :size="17" />Взять фото из другой карточки</button>
          <PhotoFromCard :open="fromCard" :to="[p.id]" :hint="p.kind || p.title.split(' ')[0]" @close="fromCard = false" @done="reloadAfterCopy" />
          <!-- Тот же сорт другой длины: одно фото на все -->
          <div v-if="p.family.length" class="mt-3 rounded-2xl bg-wine-50/60 p-3 dark:bg-night-line/50">
            <p class="text-xs font-medium muted">Это же фото поставить и на:</p>
            <div class="mt-2 flex flex-wrap gap-1.5">
              <button v-for="x in p.family" :key="x.id" type="button" class="chip h-8 gap-1 px-3 text-xs" :class="also.includes(x.id) ? 'chip-active' : ''"
                :title="x.title" @click="toggleAlso(x.id)">
                <Icon v-if="also.includes(x.id)" name="check" :size="12" />{{ famLabel(x) }}
                <span v-if="x.same_photo" class="opacity-70">· то же фото</span><span v-else-if="x.photos" class="opacity-70">· своё фото</span>
              </button>
            </div>
          </div>
          <RouterLink v-if="nav?.next && p.images.some((i) => !i.placeholder)" :to="cardTo(nav.next)"
            class="mt-3 flex items-center justify-between rounded-2xl bg-emerald-50 px-4 py-3 text-sm font-semibold text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">
            Фото есть ✓ Следующая карточка<Icon name="chevron" :size="18" /></RouterLink>
          <div class="mt-4 grid grid-cols-3 gap-3 sm:grid-cols-4 lg:grid-cols-5">
            <div v-for="i in p.images" :key="i.id" class="group relative aspect-[4/5] overflow-hidden rounded-2xl bg-wine-50 dark:bg-night-line" :class="i.is_main ? 'ring-2 ring-wine-600' : ''">
              <img :src="i.thumb" alt="" class="absolute inset-0 h-full w-full object-cover" />
              <span v-if="i.is_main" class="absolute left-1.5 top-1.5 rounded-full bg-wine-700 px-2 py-0.5 text-[10px] font-bold text-white">главное</span>
              <span v-if="i.placeholder" class="absolute bottom-1.5 left-1.5 rounded-full bg-amber-400 px-2 py-0.5 text-[10px] font-bold text-amber-950">фото вида</span>
              <div class="absolute inset-x-1.5 bottom-1.5 flex justify-end gap-1 opacity-100 transition sm:opacity-0 sm:group-hover:opacity-100">
                <button v-if="!i.is_main" class="grid h-7 w-7 place-items-center rounded-full bg-white/95 text-wine-800 shadow" title="Сделать главным" @click="setMain(i)"><Icon name="check" :size="14" /></button>
                <button class="grid h-7 w-7 place-items-center rounded-full bg-white/95 text-wine-800 shadow" title="Удалить" @click="delImg(i)"><Icon name="trash" :size="14" /></button>
              </div>
            </div>
            <!-- фото в пути: превью из памяти телефона + шкала и процент -->
            <div v-for="j in myJobs" :key="j.key" class="relative aspect-[4/5] overflow-hidden rounded-2xl bg-wine-50 dark:bg-night-line">
              <img :src="previewOf(j)" alt="" class="absolute inset-0 h-full w-full object-cover" />
              <PhotoProgress :job="j" />
            </div>
            <button class="grid aspect-[4/5] place-items-center rounded-2xl border-2 border-dashed border-wine-200 text-wine-400 transition hover:border-wine-400 hover:text-wine-600 dark:border-night-line" @click="picker?.gallery()">
              <span class="text-center text-xs"><Icon name="plus" class="mx-auto" />Добавить</span>
            </button>
          </div>
          <p v-if="p.images.some((i) => i.credit)" class="mt-3 break-all text-[11px] muted">Фото вида: {{ p.images.find((i) => i.credit)?.credit }}</p>
        </section>

        <!-- Основное -->
        <form class="card space-y-4 p-5" @submit.prevent="save">
          <p class="font-semibold">Карточка</p>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Название в каталоге</span><input v-model="form.title" class="input" required maxlength="300" /></label>
          <div class="grid grid-cols-2 items-end gap-3">
            <label class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.kind }}</span><input v-model="form.kind" class="input" :placeholder="vocab.kind_hint" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.variety }}</span><input v-model="form.variety" class="input" :placeholder="vocab.variety_hint" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">Страна</span><input v-model="form.country" class="input" :placeholder="vocab.country_hint" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">Цвет</span><input v-model="form.color" class="input" placeholder="" /></label>
            <label v-if="vocab.length" class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.length }}, см</span><input v-model="form.stem_length_cm" type="number" min="0" class="input" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.pack_qty }}</span><input v-model="form.pack_qty" type="number" min="0" class="input" /></label>
            <label class="col-span-2 block"><span class="mb-1 block text-xs font-medium muted">Единица продажи</span>
              <select v-model="form.price_unit" class="input"><option v-for="(l, k) in UNIT" :key="k" :value="k">{{ l }}</option></select></label>
          </div>

          <div>
            <p class="mb-1.5 text-xs font-medium muted">Категории</p>
            <!-- только выбранные (первая — основная) и «Добавить»: весь список категорий — в выпадающем меню -->
            <div class="flex flex-wrap gap-1.5">
              <span v-for="(id, i) in form.category_ids" :key="id" class="inline-flex h-8 max-w-full items-center gap-1 rounded-full py-1 pl-3 pr-1 text-xs"
                :class="i === 0 ? 'bg-wine-700 text-white dark:bg-wine-600' : 'bg-wine-50 dark:bg-night-line'">
                <span class="truncate">{{ catPath(id) }}</span><span v-if="i === 0 && form.category_ids.length > 1" class="shrink-0 opacity-75">· основная</span>
                <button type="button" class="grid h-6 w-6 shrink-0 place-items-center rounded-full hover:bg-black/10" :aria-label="`Убрать «${catPath(id)}»`" @click="toggleCat(id)"><Icon name="x" :size="12" /></button>
              </span>
              <label class="relative inline-flex h-8 items-center gap-1 rounded-full border border-dashed border-wine-200 px-3 text-xs font-semibold text-wine-700 dark:border-night-line dark:text-wine-300">
                <Icon name="plus" :size="14" />{{ form.category_ids.length ? 'Ещё категория' : 'Выбрать категорию' }}
                <select class="absolute inset-0 cursor-pointer opacity-0" aria-label="Добавить категорию" :value="''" @change="addCat($event)">
                  <option value="" disabled>Добавить категорию</option>
                  <option v-for="x in catTree.filter((y) => !form.category_ids.includes(y.c.id))" :key="x.c.id" :value="x.c.id">{{ x.path.join(' › ') }}</option>
                </select>
              </label>
            </div>
          </div>

          <div>
            <p class="mb-1.5 text-xs font-medium muted">Другие названия<span class="max-sm:hidden"> — помогают поиску и сопоставлению с прайсом</span></p>
            <div class="flex flex-wrap gap-1.5">
              <span v-for="(a, i) in form.aliases" :key="a" class="inline-flex items-center gap-1 rounded-full bg-wine-50 py-1 pl-3 pr-1 text-xs dark:bg-night-line">{{ a }}
                <button type="button" class="grid h-5 w-5 place-items-center rounded-full hover:bg-white dark:hover:bg-night-card" aria-label="Убрать" @click="form.aliases.splice(i, 1)"><Icon name="x" :size="12" /></button></span>
            </div>
            <div class="mt-2 flex gap-2"><input v-model="aliasInput" class="input h-10 text-sm" placeholder="Например: Ред Пиано" @keydown.enter.prevent="addAlias" /><button type="button" class="btn-ghost h-10 text-sm" @click="addAlias">Добавить</button></div>
          </div>

          <div>
            <p class="mb-1.5 text-xs font-medium muted">Дополнительные характеристики</p>
            <div v-for="(a, i) in form.attrs" :key="i" class="mb-2 flex gap-2">
              <input v-model="a.k" class="input h-10 w-40 text-sm" placeholder="Бутон, см" />
              <input v-model="a.v" class="input h-10 flex-1 text-sm" placeholder="6" />
              <button type="button" class="grid h-10 w-10 shrink-0 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Удалить" @click="form.attrs.splice(i, 1)"><Icon name="trash" :size="16" /></button>
            </div>
            <button type="button" class="btn-ghost h-9 text-xs" @click="form.attrs.push({ k: '', v: '' })"><Icon name="plus" :size="14" />Характеристика</button>
          </div>

          <label class="block"><span class="mb-1 block text-xs font-medium muted">Описание</span>
            <textarea v-model="form.description" class="input h-28 resize-y py-3" maxlength="4000" placeholder="Необязательно: стойкость, особенности, для каких букетов" /></label>
          <div class="flex gap-2">
            <button class="btn-primary max-sm:flex-1" :disabled="busy">Сохранить</button>
            <button v-if="!p.hidden" type="button" class="btn-ghost max-sm:flex-1" :disabled="busy" @click="setHidden(true)">Скрыть<span class="max-sm:hidden"> из каталога</span></button>
            <button v-else type="button" class="btn-ghost max-sm:flex-1" :disabled="busy" @click="setHidden(false)">Показывать<span class="max-sm:hidden"> в каталоге</span></button>
          </div>
          <label v-if="info.has('preorder')" class="flex cursor-pointer items-center justify-between gap-3 rounded-2xl bg-wine-50/60 px-4 py-3 dark:bg-night-line/60">
            <span class="min-w-0"><span class="block text-sm font-medium">Показывать в предзаказе</span>
              <span class="block text-xs muted">Выключите, если позицию больше не возят</span></span>
            <input type="checkbox" class="toggle" :checked="!p.no_preorder" :disabled="busy" @change="setPreorder(($event.target as HTMLInputElement).checked)" />
          </label>
        </form>
      </div>

      <aside class="space-y-4">
        <section class="card p-5">
          <p class="font-semibold">Позиция в прайсе</p>
          <template v-if="p.price_item">
            <p class="mt-2 text-sm">«{{ p.price_item.raw_name }}»<span v-if="p.price_item.supplier_code" class="muted"> · код {{ p.price_item.supplier_code }}</span></p>
            <dl class="mt-3 grid grid-cols-2 gap-2 text-sm">
              <div><dt class="text-xs muted">За {{ perUnit }}</dt><dd class="font-semibold tabular-nums">{{ money(p.price_item.price_per_stem) }}</dd></div>
              <div><dt class="text-xs muted">За упаковку</dt><dd class="font-semibold tabular-nums">{{ money(p.price) }}</dd></div>
              <div><dt class="text-xs muted">В упаковке</dt><dd>{{ p.price_item.pack_qty ?? '—' }} шт.</dd></div>
            </dl>
          </template>
          <p v-else class="mt-2 text-sm muted">В текущем прайсе позиции нет — карточка не видна клиентам.</p>
          <p v-if="p.match_keys.length" class="mt-3 text-xs muted">Запомненные сопоставления: {{ p.match_keys.join(' · ') }}</p>
        </section>

        <section v-if="p.locked_fields.length" class="card p-5">
          <p class="font-semibold">Ручные правки</p>
          <p class="mt-1 text-xs muted">Эти поля не меняются при загрузке нового прайса.</p>
          <div class="mt-3 flex flex-wrap gap-1.5">
            <button v-for="f in p.locked_fields" :key="f" class="inline-flex items-center gap-1 rounded-full bg-amber-50 px-3 py-1 text-xs dark:bg-amber-900/20" title="Снова обновлять из прайса" @click="unlock(f)">
              {{ LOCK_LABEL[f] ?? f }}<Icon name="x" :size="12" /></button>
          </div>
        </section>

        <section v-if="p.price_history.length" class="card p-5">
          <p class="font-semibold">История цен</p>
          <ul class="mt-2 space-y-1.5 text-sm">
            <li v-for="(h, i) in p.price_history" :key="i" class="flex justify-between gap-3">
              <span class="muted">{{ dateTime(h.at) }}</span>
              <span class="tabular-nums">{{ money(h.price_per_stem) }}<span class="muted"> / {{ money(h.pack) }}</span></span>
            </li>
          </ul>
        </section>
      </aside>
    </div>

  </template>
</template>
