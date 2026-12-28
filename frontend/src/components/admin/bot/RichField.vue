<script setup lang="ts">
// Визуальный редактор текста бота: жирный/курсив видны сразу, поля для подстановки — «плашки».
// Наружу — шаблон Telegram HTML: <b>, <i>, <u>, <s>, <code>, {поле}, переводы строк.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'

export interface VarInfo { label: string; hint: string }
const props = defineProps<{
  modelValue: string
  vars: string[]
  catalog: Record<string, VarInfo>
  plain?: boolean
  multiline?: boolean
  limit: number
  isDefault: boolean
  label?: string
}>()
const emit = defineEmits<{ 'update:modelValue': [string]; reset: []; focus: [] }>()

const box = ref<HTMLDivElement | null>(null)
const varsOpen = ref(false)
const active = ref<Record<string, boolean>>({})
let last = ''
let saved: Range | null = null

const escHtml = (t: string) => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
const unescHtml = (t: string) => t.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&')

function pill(name: string) {
  const lbl = props.catalog[name]?.label ?? name
  return `<span class="var-pill" contenteditable="false" data-var="${name}">${escHtml(lbl)}</span>`
}
function toHtml(tpl: string) {
  // Разрешены только теги форматирования Telegram без атрибутов: шаблон с сервера не должен выполнять разметку/скрипты
  const body = props.plain ? escHtml(tpl) : tpl.replace(/<(?!\/?(b|i|u|s|code)>)/g, '&lt;')
  return body.replace(/\{(\w+)\}/g, (m, k) => (props.vars.includes(k) ? pill(k) : m)).replace(/\n/g, '<br>')
}
function fromDom(root: Node): string {
  let out = ''
  const walk = (n: Node, first: boolean) => {
    if (n.nodeType === Node.TEXT_NODE) { const t = (n.textContent ?? '').replace(/​/g, ''); out += props.plain ? t : escHtml(t); return }
    if (!(n instanceof HTMLElement)) return
    if (n.dataset.var) { out += `{${n.dataset.var}}`; return }
    const tag = n.tagName
    if (tag === 'BR') { out += '\n'; return }
    const block = tag === 'DIV' || tag === 'P'
    if (block && !first && !out.endsWith('\n')) out += '\n'
    const fmt = props.plain ? '' : ({ B: 'b', STRONG: 'b', I: 'i', EM: 'i', U: 'u', S: 's', STRIKE: 's', DEL: 's', CODE: 'code' } as Record<string, string>)[tag] ?? ''
    if (fmt) out += `<${fmt}>`
    n.childNodes.forEach((c, i) => walk(c, i === 0 && first))
    if (fmt) out += `</${fmt}>`
  }
  root.childNodes.forEach((c, i) => walk(c, i === 0))
  return out.replace(/<(b|i|u|s|code)><\/\1>/g, '').replace(/\n$/, '')
}
function paint(v: string) {
  if (!box.value) return
  box.value.innerHTML = toHtml(v)
  last = v
}
function onInput() {
  if (!box.value) return
  let v = fromDom(box.value)
  if (!props.multiline) v = v.replace(/\n/g, ' ')
  last = v
  emit('update:modelValue', v)
}
watch(() => props.modelValue, (v) => { if (v !== last) paint(v) })
onMounted(() => paint(props.modelValue))

// длина — как увидит клиент (без разметки, поле ≈ 12 символов)
const length = computed(() => unescHtml(props.modelValue.replace(/<[^>]+>/g, '')).replace(/\{\w+\}/g, '············').length)

function remember() {
  const sel = getSelection()
  if (sel && sel.rangeCount && box.value?.contains(sel.anchorNode)) {
    saved = sel.getRangeAt(0).cloneRange()
    if (!props.plain) active.value = { b: document.queryCommandState('bold'), i: document.queryCommandState('italic'),
      u: document.queryCommandState('underline'), s: document.queryCommandState('strikeThrough') }
  }
}
function restore() {
  box.value?.focus()
  const sel = getSelection()
  if (saved && sel) { sel.removeAllRanges(); sel.addRange(saved) }
}
onMounted(() => document.addEventListener('selectionchange', remember))
onBeforeUnmount(() => document.removeEventListener('selectionchange', remember))

function cmd(c: 'bold' | 'italic' | 'underline' | 'strikeThrough') {
  restore(); document.execCommand(c); onInput(); remember()
}
function code() {
  restore()
  const sel = getSelection()
  if (!sel || !sel.rangeCount) return
  const r = sel.getRangeAt(0)
  const el = document.createElement('code')
  el.textContent = r.toString() || 'код'
  r.deleteContents(); r.insertNode(el)
  r.setStartAfter(el); r.collapse(true); sel.removeAllRanges(); sel.addRange(r)
  onInput()
}
function insertVar(name: string) {
  varsOpen.value = false
  restore()
  const sel = getSelection()
  if (!box.value) return
  let r: Range
  if (sel && sel.rangeCount && box.value.contains(sel.anchorNode)) r = sel.getRangeAt(0)
  else { r = document.createRange(); r.selectNodeContents(box.value); r.collapse(false) }
  const tmp = document.createElement('div'); tmp.innerHTML = pill(name)
  const node = tmp.firstChild!
  r.deleteContents(); r.insertNode(node)
  r.setStartAfter(node); r.collapse(true); sel?.removeAllRanges(); sel?.addRange(r)
  onInput(); remember()
}
function onKey(e: KeyboardEvent) {
  if (e.key === 'Enter') {
    e.preventDefault()
    if (props.multiline && !document.execCommand('insertLineBreak')) document.execCommand('insertHTML', false, '<br>')
  }
}
function onPaste(e: ClipboardEvent) {
  e.preventDefault()
  let t = e.clipboardData?.getData('text/plain') ?? ''
  if (!props.multiline) t = t.replace(/\s*\n\s*/g, ' ')
  document.execCommand('insertText', false, t)
}
defineExpose({ focus: () => box.value?.focus() })
</script>

<template>
  <div class="rounded-2xl border border-wine-100 bg-white transition focus-within:border-wine-400 focus-within:ring-4 focus-within:ring-wine-100 dark:border-night-line dark:bg-night-card dark:focus-within:ring-wine-900">
    <div class="flex flex-wrap items-center gap-0.5 border-b border-wine-50 px-1.5 py-1 dark:border-night-line">
      <template v-if="!plain">
        <button v-for="b in [{ c: 'bold', k: 'b', t: 'Жирный (Ctrl+B)', cls: 'font-bold' }, { c: 'italic', k: 'i', t: 'Курсив (Ctrl+I)', cls: 'italic font-serif' },
                             { c: 'underline', k: 'u', t: 'Подчёркнутый (Ctrl+U)', cls: 'underline' }, { c: 'strikeThrough', k: 's', t: 'Зачёркнутый', cls: 'line-through' }] as const"
          :key="b.c" type="button" class="tb" :class="active[b.k] ? 'tb-on' : ''" :title="b.t" @mousedown.prevent @click="cmd(b.c)">
          <span :class="b.cls">{{ b.k === 'b' ? 'Ж' : b.k === 'i' ? 'К' : b.k === 'u' ? 'Ч' : 'З' }}</span>
        </button>
        <button type="button" class="tb font-mono text-xs" title="Моноширинный" @mousedown.prevent @click="code">&lt;/&gt;</button>
        <span class="mx-1 h-5 w-px bg-wine-100 dark:bg-night-line" />
      </template>
      <div v-if="vars.length" class="relative">
        <button type="button" class="tb gap-1 px-2 text-xs font-semibold" :class="varsOpen ? 'tb-on' : ''" @mousedown.prevent @click="varsOpen = !varsOpen">
          <span class="font-mono">{ }</span>Вставить поле<Icon name="chevron" :size="12" class="rotate-90" />
        </button>
        <div v-if="varsOpen" class="absolute left-0 top-full z-30 mt-1 w-72 rounded-2xl bg-white p-1.5 shadow-lift ring-1 ring-wine-100 dark:bg-night-card dark:ring-night-line">
          <button v-for="v in vars" :key="v" type="button" class="block w-full rounded-xl px-3 py-2 text-left hover:bg-wine-50 dark:hover:bg-night-line" @mousedown.prevent @click="insertVar(v)">
            <span class="var-pill">{{ catalog[v]?.label ?? v }}</span>
            <span v-if="catalog[v]?.hint" class="mt-0.5 block text-xs muted">{{ catalog[v].hint }}</span>
          </button>
        </div>
      </div>
      <span class="ml-auto flex items-center gap-2 pr-1 text-xs">
        <span :class="length > limit ? 'font-semibold text-red-600' : 'muted'">{{ length }}/{{ limit }}</span>
        <button v-if="!isDefault" type="button" class="inline-flex items-center gap-1 font-semibold text-wine-700 dark:text-wine-300" title="Вернуть текст по умолчанию" @click="emit('reset')">
          <Icon name="refresh" :size="12" />Как было
        </button>
      </span>
    </div>
    <div ref="box" contenteditable="true" :aria-label="label" class="rich min-h-[2.75rem] whitespace-pre-wrap break-words px-3.5 py-2.5 text-[15px] leading-relaxed outline-none"
      :class="multiline ? 'min-h-[6rem]' : ''" spellcheck="true" @input="onInput" @keydown="onKey" @paste="onPaste" @focus="emit('focus')" @click="varsOpen = false" />
  </div>
</template>

<style scoped>
.tb { @apply inline-flex h-8 min-w-8 items-center justify-center rounded-xl px-1.5 text-sm text-ink-soft transition hover:bg-wine-50 hover:text-ink dark:text-wine-200/70 dark:hover:bg-night-line dark:hover:text-wine-50; }
.tb-on { @apply bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-50; }
.rich :deep(code) { @apply rounded bg-wine-50 px-1 font-mono text-[0.9em] dark:bg-night-line; }
</style>

<style>
.var-pill { @apply mx-px inline-flex select-all items-center rounded-md bg-sky-100 px-1.5 align-baseline text-[0.85em] font-medium leading-snug text-sky-800 dark:bg-sky-900/50 dark:text-sky-200; }
</style>
