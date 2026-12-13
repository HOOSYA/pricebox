<script setup lang="ts">
import { flatten } from '@/api/catTree'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { tokens } from '@/api/client'
import { dateTime, money, perUnit, vocab } from '@/api/format'
import Icon from '@/components/Icon.vue'
import BottomSheet from '@/components/BottomSheet.vue'

interface Img { id: number; thumb: string; card: string; full: string; is_main: boolean; placeholder: boolean; credit: string | null }
interface P {
  id: number; title: string; kind: string | null; variety: string | null; country: string | null; color: string | null
  stem_length_cm: number | null; pack_qty: number | null; price_unit: string; description: string | null
  aliases: string[]; attributes: Record<string, string>; category_ids: number[]; hidden: boolean; is_active: boolean
  in_price: boolean; price: number | null; price_per_stem: number | null; locked_fields: string[]; images: Img[]
  first_seen_at: string; updated_at: string
  price_item: { raw_name: string; supplier_code: string | null; pack_qty: number | null; price_unit: string; price_per_stem: number | null; price_per_pack: number | null } | null
  price_history: { at: string; file: string; price_per_stem: number | null; pack: number | null }[]
  match_keys: string[]
}
interface Cat { id: number; name: string; parent_id: number | null }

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
onMounted(async () => { load(); cats.value = await adminApi<Cat[]>('/admin/catalog/categories') })
watch(() => props.id, () => { nextNoPhoto.value = null; load() })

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
const setHidden = (h: boolean) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}`, { method: 'PATCH', body: { hidden: h } }), h ? 'Карточка скрыта из каталога' : 'Карточка снова видна')
const unlock = (f: string) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}`, { method: 'PATCH', body: { unlock: [f] } }), 'Поле снова обновляется из прайса')
function addAlias() { const v = aliasInput.value.trim(); if (v && !form.aliases.includes(v)) form.aliases.push(v); aliasInput.value = '' }
function toggleCat(id: number) { const i = form.category_ids.indexOf(id); i >= 0 ? form.category_ids.splice(i, 1) : form.category_ids.push(id) }
const catTree = computed(() => flatten(cats.value))
const LOCK_LABEL = computed<Record<string, string>>(() => ({ title: 'название', kind: vocab.value.kind.toLowerCase(),
  variety: vocab.value.variety_short.toLowerCase(), country: 'страна', color: 'цвет', stem_length_cm: 'длина',
  pack_qty: vocab.value.pack_qty_short.toLowerCase(), price_unit: 'единица', description: 'описание', categories: 'категории', images: 'фото' }))

// ---------- фото
const fileInput = ref<HTMLInputElement | null>(null)
const cameraInput = ref<HTMLInputElement | null>(null)
// Следующая карточка без своего фото — чтобы фотографировать товары подряд
const nextNoPhoto = ref<number | null>(null)
async function loadNext() {
  try {
    const r = await adminApi<{ items: { id: number }[] }>('/admin/catalog/products', { query: { state: 'nophoto', limit: 2 } })
    nextNoPhoto.value = r.items.find((x) => x.id !== Number(props.id))?.id ?? null
  } catch { nextNoPhoto.value = null }
}
// Фото с камеры телефона (5–10 МБ) уменьшаем до 2400 px прямо на устройстве: быстрее по мобильному интернету
async function shrink(file: File): Promise<File> {
  const MAX = 2400
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' } as ImageBitmapOptions)
    const k = Math.min(1, MAX / Math.max(bmp.width, bmp.height))
    if (k === 1 && file.size < 2_000_000 && /jpe?g|png|webp/.test(file.type)) { bmp.close(); return file }
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    bmp.close()
    const blob = await new Promise<Blob | null>((res) => c.toBlob(res, 'image/jpeg', 0.88))
    return blob ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' }) : file
  } catch { return file }
}
const pending = ref<{ file: File; url: string; w: number; h: number } | null>(null)
const focus = reactive({ x: 0.5, y: 0.5 })
function pick() { fileInput.value?.click() }
async function onFiles(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files ?? [])
  ;(e.target as HTMLInputElement).value = ''
  if (!files.length) return
  if (files.length > 1) return upload(files, 0.5, 0.5)
  const url = URL.createObjectURL(files[0])
  const img = new Image()
  img.onload = () => { pending.value = { file: files[0], url, w: img.naturalWidth, h: img.naturalHeight }; focus.x = 0.5; focus.y = 0.5 }
  img.onerror = () => { error.value = 'Не удалось открыть файл как изображение' }
  img.src = url
}
// Рамка 4:5 в долях от картинки
const frame = computed(() => {
  const pnd = pending.value
  if (!pnd) return null
  const fw = pnd.w * 5 / 4 <= pnd.h ? 1 : (pnd.h * 4 / 5) / pnd.w
  const fh = pnd.w * 5 / 4 <= pnd.h ? (pnd.w * 5 / 4) / pnd.h : 1
  const left = Math.min(Math.max(focus.x - fw / 2, 0), 1 - fw)
  const top = Math.min(Math.max(focus.y - fh / 2, 0), 1 - fh)
  return { left, top, fw, fh }
})
function setFocus(ev: MouseEvent | TouchEvent) {
  const el = ev.currentTarget as HTMLElement
  const r = el.getBoundingClientRect()
  const pt = 'touches' in ev ? ev.touches[0] : ev
  focus.x = Math.min(Math.max((pt.clientX - r.left) / r.width, 0), 1)
  focus.y = Math.min(Math.max((pt.clientY - r.top) / r.height, 0), 1)
}
async function upload(files: File[], fx: number, fy: number) {
  busy.value = true; error.value = ''; flash.value = ''
  try {
    const fd = new FormData()
    for (const f of await Promise.all(files.map(shrink))) fd.append('files', f)
    fd.append('focus_x', String(fx)); fd.append('focus_y', String(fy))
    const res = await fetch(`/api/admin/catalog/products/${props.id}/images`, { method: 'POST', body: fd, headers: { Authorization: `Bearer ${tokens.staff}` } })
    const j = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(typeof j.detail === 'string' ? j.detail : `Ошибка ${res.status}`)
    fill(j as P)
    flash.value = files.length > 1 ? `Загружено фото: ${files.length}` : 'Фото загружено'
    loadNext()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function confirmUpload() {
  const pnd = pending.value!
  pending.value = null
  await upload([pnd.file], focus.x, focus.y)
  URL.revokeObjectURL(pnd.url)
}
const setMain = (i: Img) => call(() => adminApi<P>(`/admin/catalog/products/${props.id}/images/${i.id}`, { method: 'PATCH', body: { main: true } }), 'Главное фото изменено')
const delImg = (i: Img) => confirm('Удалить фото?') && call(() => adminApi<P>(`/admin/catalog/products/${props.id}/images/${i.id}`, { method: 'DELETE' }), 'Фото удалено')
const UNIT = computed(() => vocab.value.units)
</script>

<template>
  <RouterLink to="/admin/catalog" class="inline-flex items-center gap-1 text-sm font-medium muted hover:text-wine-700"><Icon name="back" :size="16" />Каталог</RouterLink>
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
            <div class="min-w-0 flex-1"><p class="font-semibold">Фотографии</p><p class="text-xs muted">Кадрируются в 4:5, сжимаются в WebP. Первое своё фото заменяет фото вида.</p></div>
            <div class="flex w-full gap-2 sm:w-auto">
              <!-- На телефоне «Снять фото» сразу открывает камеру -->
              <button class="btn-primary h-11 flex-1 whitespace-nowrap px-3 text-sm sm:hidden" :disabled="busy" @click="cameraInput?.click()"><Icon name="plus" :size="16" />Снять фото</button>
              <button class="btn h-11 flex-1 whitespace-nowrap bg-wine-50 px-3 text-sm sm:px-5 text-wine-800 dark:bg-night-line dark:text-wine-100 sm:btn-primary sm:h-10 sm:flex-none" :disabled="busy" @click="pick">
                <span class="sm:hidden">Из галереи</span><span class="hidden items-center gap-2 sm:inline-flex"><Icon name="plus" :size="16" />Загрузить</span></button>
            </div>
            <input ref="fileInput" type="file" accept="image/jpeg,image/png,image/webp,image/heic" multiple class="hidden" @change="onFiles" />
            <input ref="cameraInput" type="file" accept="image/*" capture="environment" class="hidden" @change="onFiles" />
          </div>
          <RouterLink v-if="nextNoPhoto && p.images.some((i) => !i.placeholder)" :to="`/admin/catalog/${nextNoPhoto}`"
            class="mt-3 flex items-center justify-between rounded-2xl bg-emerald-50 px-4 py-3 text-sm font-semibold text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200">
            Фото есть ✓ Следующая карточка без фото<Icon name="chevron" :size="18" /></RouterLink>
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
            <button class="grid aspect-[4/5] place-items-center rounded-2xl border-2 border-dashed border-wine-200 text-wine-400 transition hover:border-wine-400 hover:text-wine-600 dark:border-night-line" :disabled="busy" @click="pick">
              <span class="text-center text-xs"><Icon name="plus" class="mx-auto" />{{ busy ? 'Загрузка…' : 'Добавить' }}</span>
            </button>
          </div>
          <p v-if="p.images.some((i) => i.credit)" class="mt-3 break-all text-[11px] muted">Фото вида: {{ p.images.find((i) => i.credit)?.credit }}</p>
        </section>

        <!-- Основное -->
        <form class="card space-y-4 p-5" @submit.prevent="save">
          <p class="font-semibold">Карточка</p>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Название в каталоге</span><input v-model="form.title" class="input" required maxlength="300" /></label>
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.kind }}</span><input v-model="form.kind" class="input" :placeholder="vocab.kind_hint" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.variety }}</span><input v-model="form.variety" class="input" :placeholder="vocab.variety_hint" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">Страна</span><input v-model="form.country" class="input" :placeholder="vocab.country_hint" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">Цвет</span><input v-model="form.color" class="input" placeholder="" /></label>
            <label v-if="vocab.length" class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.length }}, см</span><input v-model="form.stem_length_cm" type="number" min="0" class="input" /></label>
            <label class="block"><span class="mb-1 block text-xs font-medium muted">{{ vocab.pack_qty }}</span><input v-model="form.pack_qty" type="number" min="0" class="input" /></label>
            <label class="block sm:col-span-2"><span class="mb-1 block text-xs font-medium muted">Единица продажи</span>
              <select v-model="form.price_unit" class="input"><option v-for="(l, k) in UNIT" :key="k" :value="k">{{ l }}</option></select></label>
          </div>

          <div>
            <p class="mb-1.5 text-xs font-medium muted">Категории (первая — основная)</p>
            <div class="flex flex-wrap gap-1.5">
              <button v-for="x in catTree" :key="x.c.id" type="button" class="chip h-8 px-3 text-xs" :class="form.category_ids.includes(x.c.id) ? 'chip-active' : ''" @click="toggleCat(x.c.id)">{{ x.path.join(' › ') }}</button>
            </div>
          </div>

          <div>
            <p class="mb-1.5 text-xs font-medium muted">Альтернативные названия — помогают поиску и сопоставлению с прайсом</p>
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
          <div class="flex flex-wrap gap-2">
            <button class="btn-primary" :disabled="busy">Сохранить</button>
            <button v-if="!p.hidden" type="button" class="btn-ghost" :disabled="busy" @click="setHidden(true)">Скрыть из каталога</button>
            <button v-else type="button" class="btn-ghost" :disabled="busy" @click="setHidden(false)">Показывать в каталоге</button>
          </div>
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

    <BottomSheet :open="!!pending" title="Кадр для карточки" wide @close="pending = null">
      <p class="mb-3 text-sm muted">Нажмите на главное в кадре — рамка 4:5 сдвинется к этой точке. Так фото будет выглядеть в каталоге.</p>
      <div v-if="pending && frame" class="relative mx-auto w-fit max-w-full touch-none select-none overflow-hidden rounded-2xl" @click="setFocus" @touchstart.prevent="setFocus" @touchmove.prevent="setFocus">
        <img :src="pending.url" alt="" class="block max-h-[55dvh] max-w-full" draggable="false" />
        <div class="pointer-events-none absolute border-2 border-white shadow-[0_0_0_9999px_rgba(20,11,14,.55)]"
          :style="{ left: frame.left * 100 + '%', top: frame.top * 100 + '%', width: frame.fw * 100 + '%', height: frame.fh * 100 + '%' }" />
      </div>
      <div class="mt-4 flex gap-2">
        <button class="btn-ghost flex-1" @click="pending = null">Отмена</button>
        <button class="btn-primary flex-1" :disabled="busy" @click="confirmUpload">Загрузить</button>
      </div>
    </BottomSheet>
  </template>
</template>
