<script setup lang="ts">
// Редактор сообщений и кнопок ботов (общий для Telegram и MAX): экран сценария → текст, сетка кнопок, превью «как в Telegram».
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { useInfo } from '@/stores/info'
import Icon from '@/components/Icon.vue'
import RichField, { type VarInfo } from '@/components/admin/bot/RichField.vue'
import TgPhone, { type PBtn, type PMsg } from '@/components/admin/bot/TgPhone.vue'

type Kind = 'text' | 'button' | 'command' | 'about' | 'short'
interface Item { key: string; label: string; kind: Kind; limit: number; vars: string[]; default: string; value: string | null }
interface Screen { key: string; group: string; title: string; hint: string; message: string | null; kb: string | string[][]; parts: string[]; profile?: 'client' | 'staff' }
interface Data { screens: Screen[]; texts: Record<string, Item>; vars: Record<string, VarInfo>; samples: Record<string, string>
  layout: { menu: string[][] }; layout_default: { menu: string[][] }; menu_required: string[]; row_max: number }

const info = useInfo()
const d = ref<Data | null>(null)
const draft = reactive<Record<string, string>>({})
const menu = ref<string[][]>([])
const cur = ref('start')
const focusKey = ref<string | null>(null)
const picked = ref<string | null>(null)
const listOpen = ref(false)
const busy = ref(false)
const msg = ref<{ ok?: string; err?: string }>({})

function take(r: Data) {
  d.value = r
  for (const it of Object.values(r.texts)) draft[it.key] = it.value ?? it.default
  menu.value = r.layout.menu.map((row) => [...row])
}
onMounted(async () => { try { take(await adminApi<Data>('/admin/bot-texts')) } catch (e) { msg.value = { err: (e as Error).message } } })

const screen = computed(() => d.value?.screens.find((s) => s.key === cur.value) ?? d.value?.screens[0])
const groups = computed(() => {
  const g: { title: string; items: Screen[] }[] = []
  for (const s of d.value?.screens ?? []) {
    const last = g[g.length - 1]
    if (last?.title === s.group) last.items.push(s); else g.push({ title: s.group, items: [s] })
  }
  return g
})
const it = (k: string) => d.value!.texts[k]
const plainKind = (k: string) => it(k).kind !== 'text'
const isDefault = (k: string) => draft[k] === it(k).default
const stored = (k: string) => it(k).value ?? it(k).default
const changed = computed(() => (d.value ? Object.keys(d.value.texts).filter((k) => draft[k] !== stored(k)) : []))
const same = (a: string[][], b: string[][]) => JSON.stringify(a) === JSON.stringify(b)
const layoutChanged = computed(() => !!d.value && !same(menu.value, d.value.layout.menu))
const menuCustom = computed(() => !!d.value && !same(menu.value, d.value.layout_default.menu))
const dirty = computed(() => changed.value.length + (layoutChanged.value ? 1 : 0))

/** ключи текстов экрана — для отметки «изменено» в списке */
function keysOf(s: Screen) {
  const ks = [...(s.message ? [s.message] : []), ...s.parts]
  const kb = s.kb === '@menu' ? menu.value : (s.kb as string[][])
  for (const row of kb) for (const b of row) if (!b.startsWith('*')) ks.push(...(b === 'menu.sub' ? ['menu.sub_on', 'menu.sub_off'] : [b]))
  return ks
}
const screenCustom = (s: Screen) => keysOf(s).some((k) => d.value!.texts[k] && !isDefault(k)) || (s.kb === '@menu' && menuCustom.value)

function open(k: string) { cur.value = k; focusKey.value = null; picked.value = null; listOpen.value = false }
const flat = computed(() => d.value?.screens ?? [])
const idx = computed(() => flat.value.findIndex((s) => s.key === screen.value?.key))
const step = (n: number) => { const s = flat.value[idx.value + n]; if (s) open(s.key) }
const kbRows = (s: Screen) => (s.kb === '@menu' ? menu.value : (s.kb as string[][]))

// ---------- предпросмотр
const escH = (t: string) => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
function sampleHtml(tpl: string) {
  const s = d.value!.samples
  const safe = tpl.replace(/<(?!\/?(b|i|u|s|code)>)/g, '&lt;')
  return safe.replace(/\{(\w+)\}/g, (m, k) => (k in s ? (k === 'price' ? s[k] : escH(s[k])) : m))
    .replace(/,\s*([!?.])/g, '$1').replace(/\n/g, '<br>')
}
const sampleText = (tpl: string) => tpl.replace(/\{(\w+)\}/g, (m, k) => d.value!.samples[k] ?? m)
const btnText = (id: string) => sampleText(draft[id === 'menu.sub' ? 'menu.sub_on' : id] ?? '')
const kbOf = (s: Screen): PBtn[][] =>
  kbRows(s).map((row) => row.map((b) => (b.startsWith('*') ? { text: b.slice(1), fixed: true } : { id: b, text: btnText(b) })))

const preview = computed<PMsg[]>(() => {
  const s = screen.value
  if (!s || !d.value) return []
  const f = focusKey.value && s.parts.includes(focusKey.value) ? focusKey.value : null
  if (f && it(f).kind === 'text') {
    if (f === 'start.price' || f === 'start.no_price') return [{ html: sampleHtml(draft['start.message'].replace('{price}', draft[f])), kb: kbOf(s) }]
    if (f === 'start.link') return [{ html: sampleHtml(draft['start.message']) + '<br><br>' + sampleHtml(draft[f]), kb: kbOf(s), note: 'Новому клиенту' }]
    return [{ html: sampleHtml(draft[f]) }]
  }
  if (!s.message) return []
  const kb = kbOf(s)
  if (f && it(f).kind === 'button') kb.push([{ id: f, text: btnText(f) }])
  return [{ html: sampleHtml(draft[s.message]), kb }]
})
const profilePreview = computed(() => {
  const s = screen.value
  if (!s?.profile || !d.value) return null
  if (s.profile === 'staff') return { about: sampleText(draft['bot.staff_about']), short: sampleText(draft['bot.staff_short']), menuButton: 'Админка', commands: [] }
  return { about: sampleText(draft['bot.about']), short: sampleText(draft['bot.short']), menuButton: draft['bot.menu_button'],
    commands: ['start', 'novinki', 'orders', 'manager', 'subscribe'].map((c) => ({ c, d: draft[`cmd.${c}`] })) }
})
const botName = computed(() => info.info?.brand?.short || info.info?.brand?.name || 'Бот')

// ---------- сетка главного меню
const MAX = computed(() => d.value?.row_max ?? 3)
const ALL_MENU = ['menu.catalog', 'menu.new', 'menu.orders', 'menu.talk', 'menu.sub', 'menu.phone']
const hidden = computed(() => ALL_MENU.filter((b) => !menu.value.some((r) => r.includes(b))))
const pos = (id: string): [number, number] => { for (let r = 0; r < menu.value.length; r++) { const c = menu.value[r].indexOf(id); if (c >= 0) return [r, c] } return [-1, -1] }
const pickedPos = computed(() => (picked.value ? pos(picked.value) : [-1, -1] as [number, number]))
const isMenuBtn = computed(() => screen.value?.kb === '@menu' && !!picked.value && pickedPos.value[0] >= 0)
function mutate(fn: (rows: string[][]) => void) { const rows = menu.value.map((r) => [...r]); fn(rows); menu.value = rows.filter((r) => r.length) }
function moveH(dir: -1 | 1) {
  const [r, c] = pickedPos.value
  mutate((rows) => { const row = rows[r]; const n = c + dir; if (n < 0 || n >= row.length) return; [row[c], row[n]] = [row[n], row[c]] })
}
function moveV(dir: -1 | 1) {
  const id = picked.value!, [r, c] = pickedPos.value, max = MAX.value
  mutate((rows) => {
    const single = rows[r].length === 1
    if ((dir < 0 && r === 0 && single) || (dir > 0 && r === rows.length - 1 && single)) return
    rows[r].splice(c, 1)
    if (single) {
      rows.splice(r, 1)
      const t = dir < 0 ? r - 1 : r
      if (rows[t].length < max) { if (dir < 0) rows[t].push(id); else rows[t].unshift(id) } else rows.splice(t + 1, 0, [id])
    } else {
      const t = r + dir
      if (rows[t] && rows[t].length < max) { if (dir < 0) rows[t].push(id); else rows[t].unshift(id) } else rows.splice(dir < 0 ? r : r + 1, 0, [id])
    }
  })
}
function ownRow() { const id = picked.value!, [r, c] = pickedPos.value; mutate((rows) => { if (rows[r].length < 2) return; rows[r].splice(c, 1); rows.splice(r + 1, 0, [id]) }) }
function hideBtn() { const [r, c] = pickedPos.value; mutate((rows) => rows[r].splice(c, 1)); picked.value = null }
function showBtn(id: string) { mutate((rows) => rows.push([id])); picked.value = id }
const resetMenu = () => { menu.value = d.value!.layout_default.menu.map((r) => [...r]) }
const canMove = computed(() => {
  const [r, c] = pickedPos.value, rows = menu.value
  if (r < 0) return { l: false, r: false, u: false, d: false, own: false }
  const single = rows[r].length === 1
  return { l: c > 0, r: c < rows[r].length - 1, u: !(r === 0 && single), d: !(r === rows.length - 1 && single), own: !single }
})
function pick(id: string) { picked.value = picked.value === id ? null : id; focusKey.value = null }
const pickedKeys = computed(() => (picked.value === 'menu.sub' ? ['menu.sub_on', 'menu.sub_off'] : picked.value ? [picked.value] : []))
watch(cur, () => { picked.value = null })

// ---------- сохранение
async function save() {
  busy.value = true; msg.value = {}
  const keys = changed.value
  const profile = keys.some((k) => k.startsWith('bot.') || k.startsWith('cmd.'))
  try {
    take(await adminApi<Data>('/admin/bot-texts', { method: 'PUT', body: {
      texts: Object.fromEntries(keys.map((k) => [k, draft[k]])),
      layout: layoutChanged.value ? { menu: menu.value } : {},
    } }))
    msg.value = { ok: 'Сохранено — боты Telegram и MAX подхватят изменения в течение минуты' }
    if (profile) {
      try {
        const r = await adminApi<{ telegram: boolean; max: boolean }>('/admin/bot-texts/apply', { method: 'POST' })
        msg.value = { ok: 'Сохранено и обновлено в ' + [r.telegram && 'Telegram', r.max && 'MAX (команды)'].filter(Boolean).join(' и ') }
      } catch (e) { msg.value = { ok: 'Сохранено', err: `Профиль бота не обновился: ${(e as Error).message}` } }
    }
  } catch (e) { msg.value = { err: (e as Error).message } } finally { busy.value = false }
}
function discard() { if (d.value) take(d.value); msg.value = {} }
const LABEL: Record<string, string> = { 'menu.sub_on': 'Когда уведомления включены', 'menu.sub_off': 'Когда выключены' }
</script>

<template>
  <div v-if="d && screen">
    <!-- ===== выбор экрана ===== -->
    <div class="relative flex items-center gap-2">
      <button class="flex min-w-0 flex-1 items-center gap-3 rounded-2xl bg-white px-4 py-2.5 text-left shadow-card transition hover:ring-1 hover:ring-wine-200 dark:bg-night-card dark:shadow-none dark:ring-1 dark:ring-night-line sm:max-w-md"
        @click="listOpen = !listOpen">
        <span class="min-w-0 flex-1">
          <span class="block text-[11px] font-semibold uppercase tracking-wider muted">{{ screen.group }}</span>
          <span class="block truncate font-semibold">{{ screen.title }}</span>
        </span>
        <span v-if="screenCustom(screen)" class="shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">изменено</span>
        <Icon name="chevron" :size="16" class="shrink-0 muted transition" :class="listOpen ? '-rotate-90' : 'rotate-90'" />
      </button>
      <button class="nav-btn" :disabled="idx <= 0" aria-label="Предыдущий экран" @click="step(-1)"><Icon name="back" :size="18" /></button>
      <button class="nav-btn" :disabled="idx >= flat.length - 1" aria-label="Следующий экран" @click="step(1)"><Icon name="chevron" :size="18" /></button>
      <span class="hidden text-xs muted sm:inline">{{ idx + 1 }} из {{ flat.length }}</span>

      <div v-if="listOpen" class="fixed inset-0 z-30" @click="listOpen = false" />
      <div v-if="listOpen" class="absolute left-0 top-full z-40 mt-2 max-h-[70vh] w-full overflow-y-auto rounded-2xl bg-white p-2 shadow-lift ring-1 ring-wine-100 dark:bg-night-card dark:ring-night-line sm:max-w-md">
        <div v-for="g in groups" :key="g.title" class="mb-1">
          <p class="px-3 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider muted">{{ g.title }}</p>
          <button v-for="s in g.items" :key="s.key" class="flex w-full items-center gap-3 rounded-xl px-3 py-2 text-left hover:bg-wine-50 dark:hover:bg-night-line"
            :class="s.key === screen.key ? 'bg-wine-50 dark:bg-night-line' : ''" @click="open(s.key)">
            <span class="min-w-0 flex-1">
              <span class="block text-sm font-medium">{{ s.title }}</span>
              <span v-if="s.hint" class="block truncate text-xs muted">{{ s.hint }}</span>
            </span>
            <span v-if="screenCustom(s)" class="h-2 w-2 shrink-0 rounded-full bg-amber-400" title="Изменено" />
          </button>
        </div>
      </div>
    </div>
    <p v-if="screen.hint" class="mt-2 px-1 text-sm muted">{{ screen.hint }}</p>

    <div class="mt-5 grid gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
      <!-- ===== редактор ===== -->
      <div class="min-w-0 space-y-4">
        <section v-if="screen.message" class="card p-5">
          <p class="mb-2 text-sm font-semibold">Сообщение</p>
          <RichField v-model="draft[screen.message]" :vars="it(screen.message).vars" :catalog="d.vars" multiline :limit="it(screen.message).limit"
            :is-default="isDefault(screen.message)" :label="it(screen.message).label"
            @reset="draft[screen.message!] = it(screen.message!).default" @focus="focusKey = null; picked = null" />
        </section>

        <!-- кнопки -->
        <section v-if="kbRows(screen).length" class="card p-5">
          <div class="flex items-center justify-between gap-3">
            <p class="text-sm font-semibold">Кнопки</p>
            <button v-if="screen.kb === '@menu' && menuCustom" class="inline-flex items-center gap-1 text-xs font-semibold text-wine-700 dark:text-wine-300" @click="resetMenu">
              <Icon name="refresh" :size="12" />Сетка как была
            </button>
          </div>
          <p class="text-xs muted">{{ screen.kb === '@menu' ? 'Нажмите на кнопку, чтобы изменить текст или переставить её' : 'Нажмите на кнопку, чтобы изменить текст' }}</p>
          <div class="mt-3 space-y-1.5 rounded-2xl bg-wine-50/60 p-2 dark:bg-night-line/40">
            <div v-for="(row, ri) in kbOf(screen)" :key="ri" class="flex gap-1.5">
              <button v-for="(b, bi) in row" :key="bi" type="button" class="min-w-0 flex-1 truncate rounded-xl px-3 py-2.5 text-sm font-medium transition"
                :class="b.fixed ? 'cursor-default bg-white/50 text-ink-soft dark:bg-night-card/50 dark:text-wine-200/60'
                  : picked === b.id ? 'bg-wine-700 text-white shadow-lift dark:bg-wine-600' : 'bg-white text-ink shadow-sm hover:ring-2 hover:ring-wine-200 dark:bg-night-card dark:text-wine-50'"
                @click="b.id && !b.fixed && pick(b.id)">{{ b.text || ' ' }}</button>
            </div>
          </div>

          <div v-if="picked && pickedKeys.every((k) => d!.texts[k])" class="mt-4 space-y-3 rounded-2xl border border-wine-100 p-4 dark:border-night-line">
            <div v-for="k in pickedKeys" :key="k">
              <p class="mb-1.5 text-xs font-medium muted">{{ LABEL[k] ?? 'Текст кнопки' }}</p>
              <RichField v-model="draft[k]" :vars="[]" :catalog="d.vars" plain :limit="it(k).limit" :is-default="isDefault(k)" @reset="draft[k] = it(k).default" />
            </div>
            <div v-if="isMenuBtn" class="flex flex-wrap items-center gap-1.5 pt-1">
              <span class="mr-1 text-xs font-medium muted">Переставить</span>
              <button class="mv" :disabled="!canMove.l" title="Левее" aria-label="Левее" @click="moveH(-1)"><Icon name="back" :size="15" /></button>
              <button class="mv" :disabled="!canMove.r" title="Правее" aria-label="Правее" @click="moveH(1)"><Icon name="chevron" :size="15" /></button>
              <button class="mv" :disabled="!canMove.u" title="Выше" aria-label="Выше" @click="moveV(-1)"><Icon name="chevron" :size="15" class="-rotate-90" /></button>
              <button class="mv" :disabled="!canMove.d" title="Ниже" aria-label="Ниже" @click="moveV(1)"><Icon name="chevron" :size="15" class="rotate-90" /></button>
              <button class="mv px-3 text-xs" :disabled="!canMove.own" @click="ownRow">Отдельным рядом</button>
              <button v-if="!d.menu_required.includes(picked)" class="mv ml-auto px-3 text-xs !text-red-700 dark:!text-red-300" @click="hideBtn">Скрыть</button>
            </div>
          </div>
          <div v-if="screen.kb === '@menu' && hidden.length" class="mt-3 flex flex-wrap items-center gap-1.5">
            <span class="text-xs muted">Скрытые:</span>
            <button v-for="h in hidden" :key="h" class="inline-flex h-8 items-center gap-1 rounded-full border border-dashed border-wine-200 px-3 text-xs font-medium dark:border-night-line" @click="showBtn(h)">
              <Icon name="plus" :size="12" />{{ btnText(h) }}
            </button>
          </div>
        </section>

        <!-- связанные тексты -->
        <section v-if="screen.parts.length" class="card">
          <p v-if="screen.message" class="px-5 pt-4 text-sm font-semibold">В этом же сценарии</p>
          <div class="divide-y divide-wine-50 dark:divide-night-line">
            <div v-for="k in screen.parts" :key="k" class="p-5">
              <p class="mb-1.5 text-xs font-medium muted">{{ it(k).label }}</p>
              <RichField v-model="draft[k]" :vars="it(k).vars" :catalog="d.vars" :plain="plainKind(k)" :multiline="it(k).kind === 'text' || it(k).kind === 'about'"
                :limit="it(k).limit" :is-default="isDefault(k)" :label="it(k).label" @reset="draft[k] = it(k).default" @focus="focusKey = k; picked = null" />
            </div>
          </div>
        </section>
      </div>

      <!-- ===== превью ===== -->
      <div class="lg:sticky lg:top-6 lg:self-start">
        <TgPhone :name="botName" :logo="info.info?.brand?.logo" :messages="preview" :selected="picked" :profile="profilePreview" @pick="pick" />
        <p class="mt-2 text-center text-xs muted">Поля заполнены примером</p>
      </div>
    </div>

    <div v-if="dirty || msg.ok || msg.err" class="sticky bottom-[calc(var(--nav-h)+12px)] z-20 mt-6 flex flex-wrap items-center gap-3 rounded-2xl bg-white/95 p-3 shadow-lift backdrop-blur dark:bg-night-card/95 lg:bottom-4">
      <template v-if="dirty">
        <button class="btn-primary" :disabled="busy" @click="save">Сохранить · {{ dirty }}</button>
        <button class="btn-ghost" :disabled="busy" @click="discard">Отменить</button>
      </template>
      <span v-if="msg.ok && !dirty" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.ok }}</span>
      <span v-if="msg.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.err }}</span>
    </div>
  </div>
  <p v-else-if="msg.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.err }}</p>
</template>

<style scoped>
.mv { @apply inline-flex h-8 min-w-8 items-center justify-center rounded-xl bg-wine-50 px-2 text-ink transition hover:bg-wine-100 disabled:opacity-30 dark:bg-night-line dark:text-wine-50; }
.nav-btn { @apply grid h-11 w-11 shrink-0 place-items-center rounded-full bg-white shadow-card transition disabled:opacity-40 dark:bg-night-card; }
</style>
