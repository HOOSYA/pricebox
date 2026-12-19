<script setup lang="ts">
import BackButton from '@/components/BackButton.vue'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { adminApi, DECISION_LABEL, STATUS_LABEL, type PriceRowT, type PriceVersion, type ProductBrief } from '@/api/admin'
import { dateTime, money, vocab } from '@/api/format'
import BottomSheet from '@/components/BottomSheet.vue'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ id: string }>()
const router = useRouter()
const v = ref<PriceVersion | null>(null)
const rows = ref<PriceRowT[]>([])
const total = ref(0)
const filter = ref<string>('pending')
const q = ref('')
const page = ref(0)
const PAGE = 50
const err = ref('')
const busy = ref(false)
const hidden = ref<ProductBrief[] | null>(null)
const active = ref<PriceRowT | null>(null) // строка в окне сравнения
const search = ref('')
const found = ref<ProductBrief[]>([])
const remember = ref(true)
let timer: ReturnType<typeof setTimeout> | undefined

const editable = computed(() => v.value?.status === 'review')
const s = computed(() => v.value?.stats ?? {})
const tabs = computed(() => [
  { key: 'pending', label: 'Спорные', n: s.value.pending },
  { key: 'new', label: 'Новые', n: s.value.new },
  { key: 'price_changed', label: 'Изменились цены', n: s.value.price_changed },
  { key: 'pack_changed', label: vocab.value.pack_qty_short, n: s.value.pack_changed },
  { key: 'auto', label: 'Авто', n: s.value.auto },
  { key: 'confirmed', label: 'Подтверждено', n: s.value.confirmed },
  { key: 'skip', label: 'Пропуск', n: s.value.skip },
  { key: 'errors', label: 'Ошибки', n: s.value.errors },
  { key: 'all', label: 'Все', n: s.value.total },
  { key: 'hidden', label: 'Будут скрыты', n: s.value.hidden },
])

const loadError = ref('')
async function loadVersion() {
  try { v.value = await adminApi<PriceVersion>(`/admin/prices/${props.id}`) } catch (e) { loadError.value = (e as Error).message; return }
  if (v.value.status === 'parsing') timer = setTimeout(loadVersion, 1500)
  else if (v.value.status === 'mapping') initMapping()
  else if (filter.value === 'pending' && !v.value.stats.pending) filter.value = 'all'
}
async function loadRows() {
  if (!v.value || v.value.status === 'parsing' || v.value.status === 'mapping') return
  if (filter.value === 'hidden') { hidden.value = await adminApi(`/admin/prices/${props.id}/hidden`); return }
  const r = await adminApi<{ items: PriceRowT[]; total: number }>(`/admin/prices/${props.id}/rows`, {
    query: { filter: filter.value, q: q.value.trim(), limit: PAGE, offset: page.value * PAGE } })
  rows.value = r.items; total.value = r.total
}
onMounted(async () => { await loadVersion(); await loadRows() })
onBeforeUnmount(() => clearTimeout(timer))
watch(() => v.value?.status, (st, prev) => { if (prev === 'parsing' && st !== 'parsing') loadRows() })
watch([filter, q], () => { page.value = 0; loadRows() })
watch(page, loadRows)

async function decide(row: PriceRowT, decision: 'confirmed' | 'new' | 'skip' | 'pending', product_id?: number) {
  err.value = ''
  try {
    const r = await adminApi<{ row: PriceRowT; stats: PriceVersion['stats'] }>(`/admin/prices/${props.id}/rows/${row.id}`,
      { method: 'PATCH', body: { decision, product_id, remember: remember.value } })
    v.value!.stats = r.stats
    active.value = null
    await loadRows()
  } catch (e) { err.value = (e as Error).message }
}
async function bulk(decision: 'confirmed' | 'new' | 'skip') {
  const ids = rows.value.filter((r) => r.decision === 'pending').map((r) => r.id)
  if (!ids.length) return
  const r = await adminApi<{ stats: PriceVersion['stats'] }>(`/admin/prices/${props.id}/rows/bulk`, { method: 'POST', body: { ids, decision } })
  v.value!.stats = r.stats
  await loadRows()
}
async function publish() {
  if (!confirm(`Опубликовать прайс? Клиенты сразу увидят новый каталог.\n\nОбновится: ${s.value.updated ?? 0}, новых: ${s.value.new ?? 0}, будет скрыто: ${s.value.hidden ?? 0}.`)) return
  busy.value = true; err.value = ''
  try { await adminApi(`/admin/prices/${props.id}/publish`, { method: 'POST' }); await loadVersion() } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
async function discard() {
  if (!confirm('Отменить эту загрузку? Каталог не изменится.')) return
  await adminApi(`/admin/prices/${props.id}/discard`, { method: 'POST' })
  router.push('/admin/prices')
}
let st: ReturnType<typeof setTimeout>
watch(search, (t) => {
  clearTimeout(st)
  if (t.trim().length < 2) { found.value = []; return }
  st = setTimeout(async () => { found.value = await adminApi('/admin/products/search', { query: { q: t } }) }, 250)
})
function openRow(r: PriceRowT) { active.value = r; search.value = ''; found.value = []; remember.value = true }

const confClass = (c: number) => c >= 95 ? 'text-emerald-700 dark:text-emerald-400' : c >= 80 ? 'text-amber-700 dark:text-amber-400' : 'text-red-700 dark:text-red-400'
const priceDelta = (r: PriceRowT) => r.current_price?.price_per_stem != null && r.parsed.price_per_stem != null ? r.parsed.price_per_stem - r.current_price.price_per_stem : null

// --- ручная настройка колонок ---
const FIELD_LABEL: Record<string, string> = { name: 'Название', code: 'Код', price_stem: 'Цена за шт.', price_pack: 'Цена за упаковку', pack_qty: vocab.value.pack_qty_short, length: 'Длина', country: 'Страна', color: 'Цвет', variety: vocab.value.variety_short, group: 'Группа' }
const mapping = reactive<Record<string, { header_row: number; map: Record<string, number | ''> }>>({})
const saveProfile = ref(true)
function initMapping() {
  for (const st of v.value?.stats.structures ?? []) {
    mapping[st.sheet] = { header_row: st.header_row ?? 0, map: Object.fromEntries(Object.keys(FIELD_LABEL).map((f) => [f, st.column_map[f] ?? ''])) }
  }
}
async function submitMapping() {
  err.value = ''
  const column_map: Record<string, unknown> = {}
  for (const [sheet, m] of Object.entries(mapping)) {
    const map = Object.fromEntries(Object.entries(m.map).filter(([, i]) => i !== ''))
    if (map.name !== undefined) column_map[sheet] = { header_row: m.header_row, map }
  }
  try {
    await adminApi(`/admin/prices/${props.id}/mapping`, { method: 'POST', body: { column_map, save_profile: saveProfile.value } })
    await loadVersion()
  } catch (e) { err.value = (e as Error).message }
}
const colLetter = (i: number) => String.fromCharCode(65 + (i % 26))
</script>

<template>
  <BackButton to="/admin/prices" label="Прайс" />
  <p v-if="loadError" class="card mt-4 p-5 text-sm">{{ loadError }}</p>
  <div v-if="v" class="mt-2 flex flex-wrap items-start justify-between gap-4">
    <div>
      <h1 class="h-serif text-2xl sm:text-3xl">{{ v?.file_name }}</h1>
      <p class="mt-1 text-sm muted">{{ v && STATUS_LABEL[v.status] }} · загружен {{ dateTime(v?.uploaded_at) }}<template v-if="v?.price_date"> · дата в файле {{ v.price_date }}</template></p>
    </div>
    <div v-if="editable" class="flex gap-2">
      <button class="btn-ghost h-11 text-sm" @click="discard">Отменить</button>
      <button class="btn-primary h-11 text-sm" :disabled="busy || !!s.pending" :title="s.pending ? 'Сначала разберите спорные совпадения' : ''" @click="publish">
        Опубликовать прайс
      </button>
    </div>
  </div>
  <p v-if="err" class="mt-3 rounded-2xl bg-red-50 p-3 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{{ err }}</p>
  <p v-if="v?.error && v.status !== 'mapping'" class="mt-3 rounded-2xl bg-red-50 p-3 text-sm text-red-800 dark:bg-red-900/30 dark:text-red-200">{{ v.error }}</p>

  <div v-if="v?.status === 'parsing'" class="card mt-6 p-10 text-center muted">Разбираем файл и сопоставляем позиции…</div>

  <!-- Настройка колонок -->
  <section v-else-if="v?.status === 'mapping'" class="mt-6 space-y-6">
    <p class="text-sm">Не удалось автоматически найти колонки. Укажите их один раз — профиль сохранится, и такие прайсы будут распознаваться сами.</p>
    <div v-for="st in v.stats.structures" :key="st.sheet" class="card overflow-hidden p-5">
      <h2 class="font-semibold">Лист «{{ st.sheet }}»</h2>
      <label class="mt-3 block text-sm">Строка заголовков (с 1)
        <input type="number" min="1" class="input mt-1 w-32" :value="(mapping[st.sheet]?.header_row ?? 0) + 1" @input="mapping[st.sheet].header_row = Number(($event.target as HTMLInputElement).value) - 1" />
      </label>
      <div class="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <label v-for="(label, f) in FIELD_LABEL" :key="f" class="text-sm">{{ label }}
          <select v-model="mapping[st.sheet].map[f]" class="input mt-1">
            <option value="">—</option>
            <option v-for="(_, i) in (st.preview[0] as unknown[] | undefined) ?? st.headers" :key="i" :value="i">{{ colLetter(i) }}: {{ st.headers[i] || '' }}</option>
          </select>
        </label>
      </div>
      <div class="mt-4 overflow-x-auto"><table class="text-xs"><tbody>
        <tr v-for="(r, i) in st.preview" :key="i" :class="i === mapping[st.sheet]?.header_row ? 'bg-wine-50 font-semibold dark:bg-night-line' : ''">
          <td class="pr-2 muted">{{ i + 1 }}</td><td v-for="(c, j) in (r as unknown[])" :key="j" class="max-w-[180px] truncate border border-wine-50 px-2 py-1 dark:border-night-line">{{ c }}</td>
        </tr>
      </tbody></table></div>
    </div>
    <label class="flex items-center gap-2 text-sm"><input v-model="saveProfile" type="checkbox" /> Сохранить как профиль импорта</label>
    <button class="btn-primary" @click="submitMapping">Распознать с этими колонками</button>
  </section>

  <template v-else-if="v">
    <!-- Сводка -->
    <section class="mt-4 grid grid-cols-3 gap-2 sm:mt-6 sm:grid-cols-4 sm:gap-3 xl:grid-cols-7">
      <div v-for="t in [['Позиций', s.total], ['Обновятся', s.updated], ['Новые', s.new], ['Цены', s.price_changed], [vocab.pack_qty_short, s.pack_changed], ['Будут скрыты', s.hidden], ['Спорные', s.pending]]" :key="String(t[0])"
        class="card min-w-0 p-3 sm:p-4" :class="t[0] === 'Спорные' && Number(t[1]) > 0 ? 'ring-2 ring-amber-400' : ''">
        <p class="truncate text-xs muted">{{ t[0] }}</p><p class="text-xl font-bold tabular-nums sm:text-2xl">{{ t[1] ?? 0 }}</p>
      </div>
    </section>

    <div class="no-scrollbar mt-6 flex gap-2 overflow-x-auto">
      <button v-for="t in tabs" :key="t.key" class="chip" :class="{ 'chip-active': filter === t.key }" @click="filter = t.key">
        {{ t.label }} <span class="opacity-60">{{ t.n ?? 0 }}</span>
      </button>
    </div>

    <!-- Скрываемые товары -->
    <section v-if="filter === 'hidden'" class="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      <p v-if="hidden && !hidden.length" class="muted">Все товары текущего каталога есть в новом прайсе.</p>
      <div v-for="p in hidden" :key="p.id" class="card flex items-center gap-3 p-3">
        <img v-if="p.image" :src="p.image" class="h-14 w-12 rounded-xl object-cover" alt="" />
        <p class="text-sm font-medium">{{ p.title }}</p>
      </div>
    </section>

    <template v-else>
      <div class="mt-4 flex flex-wrap items-center gap-3">
        <input v-model="q" class="input max-w-sm" placeholder="Поиск по названию в прайсе" />
        <template v-if="filter === 'pending' && editable && rows.length">
          <button class="btn-ghost h-11 text-sm" @click="bulk('confirmed')">Подтвердить все предложенные</button>
          <button class="btn-ghost h-11 text-sm" @click="bulk('new')">Все — новые карточки</button>
        </template>
      </div>

      <!-- Телефон: строка прайса карточкой, нажатие — сравнить -->
      <ul class="card mt-4 divide-y divide-wine-50 overflow-hidden sm:hidden dark:divide-night-line">
        <li v-for="r in rows" :key="r.id">
          <component :is="editable ? 'button' : 'div'" class="flex w-full gap-3 px-4 py-3 text-left" :class="editable ? 'active:bg-wine-50 dark:active:bg-night-line' : ''" @click="editable && openRow(r)">
            <img v-if="r.decision !== 'new' && r.product?.image" :src="r.product.image" class="h-14 w-11 shrink-0 rounded-xl object-cover" alt="" />
            <span v-else class="grid h-14 w-11 shrink-0 place-items-center rounded-xl bg-wine-50 text-[10px] font-bold text-wine-700 dark:bg-night-line dark:text-wine-200">{{ r.decision === 'new' ? 'НОВ' : '—' }}</span>
            <span class="min-w-0 flex-1">
              <span class="block text-sm font-medium leading-snug">{{ r.name }}</span>
              <span v-if="r.decision === 'new'" class="block truncate text-xs muted">новая карточка<template v-if="r.product"> · похожа на «{{ r.product.title }}»</template></span>
              <span v-else-if="r.product" class="block truncate text-xs"><span :class="confClass(r.confidence)">{{ r.confidence }}%</span> <span class="muted">→ {{ r.product.title }}</span></span>
              <span v-for="e in r.errors" :key="e" class="block text-xs text-red-600">{{ e }}</span>
              <span class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs">
                <span class="font-semibold tabular-nums">{{ money(r.parsed.price_per_stem) }}<span v-if="priceDelta(r)" class="ml-1 font-normal" :class="priceDelta(r)! > 0 ? 'text-red-600' : 'text-emerald-600'">{{ priceDelta(r)! > 0 ? '+' : '' }}{{ money(priceDelta(r)) }}</span></span>
                <span class="muted tabular-nums">по {{ r.parsed.pack_qty ?? '—' }}<span v-if="r.current_price && r.current_price.pack_qty !== r.parsed.pack_qty" class="text-amber-600"> (было {{ r.current_price.pack_qty }})</span></span>
                <span class="font-semibold">{{ DECISION_LABEL[r.decision] }}</span>
              </span>
            </span>
            <Icon v-if="editable" name="chevron" :size="16" class="mt-1 shrink-0 muted" />
          </component>
        </li>
        <li v-if="!rows.length" class="px-4 py-10 text-center text-sm muted">Нет строк</li>
      </ul>

      <div class="card mt-4 hidden overflow-x-auto sm:block">
        <table class="w-full text-sm">
          <thead class="text-left text-xs uppercase tracking-wide muted"><tr>
            <th class="px-4 py-3">Строка прайса</th><th class="px-3 py-3">Карточка каталога</th>
            <th class="px-3 py-3 text-right">Цена за шт.</th><th class="px-3 py-3 text-right">В уп.</th><th class="px-3 py-3">Решение</th><th class="px-4 py-3" />
          </tr></thead>
          <tbody>
            <tr v-for="r in rows" :key="r.id" class="border-t border-wine-50 align-top dark:border-night-line">
              <td class="px-4 py-3">
                <p class="font-medium">{{ r.name }}</p>
                <p class="text-xs muted">стр. {{ r.row }}<template v-if="r.code"> · код {{ r.code }}</template><template v-if="r.group"> · {{ r.group }}</template></p>
                <p v-for="e in r.errors" :key="e" class="text-xs text-red-600">{{ e }}</p>
              </td>
              <td class="px-3 py-3">
                <div v-if="r.decision === 'new'">
                  <p>Новая: «{{ r.parsed.title }}»</p>
                  <p v-if="r.product" class="text-xs muted">похожа на «{{ r.product.title }}» — можно привязать через «Сравнить»</p>
                </div>
                <div v-else-if="r.product" class="flex items-center gap-2">
                  <img v-if="r.product.image" :src="r.product.image" class="h-10 w-8 rounded-xl object-cover" alt="" />
                  <div><p>{{ r.product.title }}</p><p class="text-xs" :class="confClass(r.confidence)">{{ r.confidence }}%</p></div>
                </div>
                <p v-else class="text-xs muted">—</p>
              </td>
              <td class="whitespace-nowrap px-3 py-3 text-right tabular-nums">
                {{ money(r.parsed.price_per_stem) }}
                <p v-if="priceDelta(r)" class="text-xs" :class="priceDelta(r)! > 0 ? 'text-red-600' : 'text-emerald-600'">
                  {{ priceDelta(r)! > 0 ? '+' : '' }}{{ money(priceDelta(r)) }}
                </p>
              </td>
              <td class="px-3 py-3 text-right tabular-nums">
                {{ r.parsed.pack_qty ?? '—' }}
                <p v-if="r.current_price && r.current_price.pack_qty !== r.parsed.pack_qty" class="text-xs text-amber-600">было {{ r.current_price.pack_qty }}</p>
              </td>
              <td class="px-3 py-3"><span class="whitespace-nowrap text-xs font-semibold">{{ DECISION_LABEL[r.decision] }}</span></td>
              <td class="px-4 py-3 text-right"><button v-if="editable" class="font-semibold text-wine-700 dark:text-wine-300" @click="openRow(r)">Сравнить</button></td>
            </tr>
            <tr v-if="!rows.length"><td colspan="6" class="px-4 py-10 text-center muted">Нет строк</td></tr>
          </tbody>
        </table>
      </div>
      <div v-if="total > PAGE" class="mt-4 flex items-center justify-center gap-3 text-sm">
        <button class="btn-ghost h-10" :disabled="page === 0" @click="page--">Назад</button>
        <span class="muted">{{ page * PAGE + 1 }}–{{ Math.min(total, (page + 1) * PAGE) }} из {{ total }}</span>
        <button class="btn-ghost h-10" :disabled="(page + 1) * PAGE >= total" @click="page++">Далее</button>
      </div>
    </template>
  </template>

  <!-- Сравнение: слева строка прайса, справа карточка каталога -->
  <BottomSheet :open="!!active" title="Сравнение" wide @close="active = null">
    <div v-if="active" class="space-y-4">
      <div class="grid gap-3 sm:grid-cols-2">
        <div class="rounded-3xl bg-wine-50 p-4 dark:bg-night-line">
          <p class="text-xs font-semibold uppercase tracking-wide muted">Новый прайс</p>
          <p class="mt-1 font-semibold">{{ active.name }}</p>
          <dl class="mt-2 grid grid-cols-2 gap-1 text-sm">
            <dt class="muted">Сорт</dt><dd>{{ active.parsed.variety ?? '—' }}</dd>
            <template v-if="vocab.length"><dt class="muted">Длина</dt><dd>{{ active.parsed.stem_length_cm ? active.parsed.stem_length_cm + ' см' : '—' }}</dd></template>
            <dt class="muted">{{ vocab.pack_qty_short }}</dt><dd>{{ active.parsed.pack_qty ?? '—' }}</dd>
            <dt class="muted">Цена за шт.</dt><dd>{{ money(active.parsed.price_per_stem) }}</dd>
            <dt class="muted">Код</dt><dd>{{ active.code ?? '—' }}</dd>
          </dl>
        </div>
        <div class="rounded-3xl border border-wine-100 p-4 dark:border-night-line">
          <p class="text-xs font-semibold uppercase tracking-wide muted">Карточка каталога <span v-if="active.product" :class="confClass(active.confidence)">· {{ active.confidence }}%</span></p>
          <template v-if="active.product">
            <div class="mt-2 flex gap-3">
              <img v-if="active.product.image" :src="active.product.image" class="h-24 w-20 rounded-2xl object-cover" alt="" />
              <div class="text-sm"><p class="font-semibold">{{ active.product.title }}</p>
                <p class="muted">{{ active.product.stem_length_cm ? active.product.stem_length_cm + ' см' : '' }} · в уп. {{ active.product.pack_qty ?? '—' }}</p>
                <p v-if="active.current_price" class="muted">сейчас {{ money(active.current_price.price_per_stem) }}</p>
              </div>
            </div>
            <ul class="mt-2 space-y-0.5 text-xs muted">
              <li v-for="(val, k) in active.reasons" :key="k">{{ k }}: {{ val }}</li>
            </ul>
          </template>
          <p v-else class="mt-2 text-sm muted">Подходящая карточка не найдена</p>
        </div>
      </div>

      <div v-if="active.alternatives.length">
        <p class="mb-2 text-sm font-semibold">Другие варианты</p>
        <button v-for="a in active.alternatives" :key="a.product.id" class="mb-2 flex w-full items-center gap-3 rounded-2xl border border-wine-100 p-2 text-left text-sm hover:bg-wine-50 dark:border-night-line dark:hover:bg-night-line"
          @click="decide(active!, 'confirmed', a.product.id)">
          <img v-if="a.product.image" :src="a.product.image" class="h-10 w-8 rounded-xl object-cover" alt="" />
          <span class="flex-1">{{ a.product.title }}</span><span :class="confClass(a.score)">{{ a.score }}%</span>
        </button>
      </div>

      <div>
        <input v-model="search" class="input" placeholder="Выбрать другую карточку: поиск по каталогу" />
        <button v-for="p in found" :key="p.id" class="mt-2 flex w-full items-center gap-3 rounded-2xl border border-wine-100 p-2 text-left text-sm hover:bg-wine-50 dark:border-night-line dark:hover:bg-night-line"
          @click="decide(active!, 'confirmed', p.id)">
          <img v-if="p.image" :src="p.image" class="h-10 w-8 rounded-xl object-cover" alt="" />
          <span class="flex-1">{{ p.title }}</span><span v-if="!p.is_active" class="text-xs muted">скрыта</span>
        </button>
      </div>

      <label class="flex items-center gap-2 text-sm"><input v-model="remember" type="checkbox" /> Запомнить соответствие для следующих импортов</label>
      <div class="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <button class="btn-primary text-sm" :disabled="!active.product" @click="decide(active!, 'confirmed')"><Icon name="check" :size="18" />Подтвердить</button>
        <button class="btn-ghost text-sm" @click="decide(active!, 'new')">Новая карточка</button>
        <button class="btn-ghost text-sm" @click="decide(active!, 'skip')">Пропустить</button>
        <button class="btn-ghost text-sm" @click="active = null">Закрыть</button>
      </div>
    </div>
  </BottomSheet>
</template>
