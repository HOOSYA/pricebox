<script setup lang="ts">
// Проверка связи с сервером: скачать и отправить данные разного размера и замерить, где обрывается.
// Отличает «слабый сигнал» (всё медленно, но доходит) от обрыва по пути (мелкое проходит, крупное застревает
// на первых килобайтах — так операторы режут соединения с некоторыми хостингами). Итог уходит разработчику.
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { timeoutSignal } from '@/api/client'

type Row = { label: string; kind: 'ping' | 'down' | 'up' | 'ctrl'; kb: number; state: 'wait' | 'run' | 'ok' | 'fail'; ms: number; bytes: number }
const rows = reactive<Row[]>([
  { label: 'Отклик сервера', kind: 'ping', kb: 0, state: 'wait', ms: 0, bytes: 0 },
  { label: 'Контроль: Яндекс', kind: 'ctrl', kb: 0, state: 'wait', ms: 0, bytes: 0 },
  ...[4, 16, 64, 256, 1024].map((kb) => ({ label: `Скачать ${kb >= 1024 ? kb / 1024 + ' МБ' : kb + ' КБ'}`, kind: 'down' as const, kb, state: 'wait' as const, ms: 0, bytes: 0 })),
  ...[16, 64, 256, 1024].map((kb) => ({ label: `Отправить ${kb >= 1024 ? kb / 1024 + ' МБ' : kb + ' КБ'}`, kind: 'up' as const, kb, state: 'wait' as const, ms: 0, bytes: 0 })),
])
const running = ref(false)
const sent = ref<'' | 'ok' | 'later'>('')
const LIMIT = 25_000

async function ping(r: Row) {
  const times: number[] = []
  for (let i = 0; i < 3; i++) {
    const t = performance.now()
    const res = await fetch(`/api/health?t=${Date.now()}`, { cache: 'no-store', signal: timeoutSignal(10_000) })
    if (!res.ok) throw new Error(String(res.status))
    times.push(performance.now() - t)
  }
  r.ms = Math.round(Math.min(...times))
}
async function ctrl(r: Row) {
  const t = performance.now()
  await fetch(`https://yandex.ru/favicon.ico?t=${Date.now()}`, { mode: 'no-cors', cache: 'no-store', signal: timeoutSignal(10_000) })
  r.ms = Math.round(performance.now() - t)
}
async function down(r: Row) {
  const ctl = new AbortController()
  const t0 = performance.now()
  const timer = setTimeout(() => ctl.abort(), LIMIT)
  try {
    const res = await fetch(`/api/diag/blob?kb=${r.kb}&t=${Date.now()}`, { cache: 'no-store', signal: ctl.signal })
    const rd = res.body!.getReader()
    for (;;) {
      const { done, value } = await rd.read()
      if (done) break
      r.bytes += value.length
    }
    if (r.bytes < r.kb * 1024) throw new Error('short')
  } finally { clearTimeout(timer); r.ms = Math.round(performance.now() - t0) }
}
function up(r: Row) {
  return new Promise<void>((res, rej) => {
    const xhr = new XMLHttpRequest()
    const t0 = performance.now()
    xhr.open('POST', '/api/diag/sink')
    xhr.timeout = LIMIT
    xhr.upload.onprogress = (e) => { r.bytes = e.loaded }
    xhr.onload = () => { r.ms = Math.round(performance.now() - t0); xhr.status === 200 ? (r.bytes = r.kb * 1024, res()) : rej(new Error(String(xhr.status))) }
    xhr.onerror = xhr.ontimeout = () => { r.ms = Math.round(performance.now() - t0); rej(new Error('net')) }
    const buf = new Uint8Array(r.kb * 1024)
    crypto.getRandomValues(buf.subarray(0, Math.min(buf.length, 65536)))
    xhr.send(new Blob([buf], { type: 'application/octet-stream' }))
  })
}

async function run() {
  running.value = true; sent.value = ''
  for (const r of rows) { r.state = 'wait'; r.ms = 0; r.bytes = 0 }
  for (const r of rows) {
    r.state = 'run'
    try {
      await (r.kind === 'ping' ? ping(r) : r.kind === 'ctrl' ? ctrl(r) : r.kind === 'down' ? down(r) : up(r))
      r.state = 'ok'
    } catch { r.state = 'fail' }
  }
  running.value = false
  report()
}

const verdict = computed(() => {
  if (running.value || rows.some((r) => r.state === 'wait')) return null
  const ok = (k: Row['kind']) => rows.filter((r) => r.kind === k)
  const pingOk = rows[0].state === 'ok'
  const ctrlOk = rows[1].state === 'ok'
  const bigFail = [...ok('down'), ...ok('up')].filter((r) => r.kb >= 64 && r.state === 'fail')
  const smallOk = ok('down').filter((r) => r.kb <= 16 && r.state === 'ok').length > 0
  if (!pingOk && !ctrlOk) return { tone: 'bad', title: 'Интернета нет', text: 'Не открывается ни наш сервер, ни Яндекс. Это сеть телефона.' }
  if (!pingOk && ctrlOk) return { tone: 'bad', title: 'Наш сервер недоступен, интернет есть', text: 'Яндекс открывается, а наш сервер — нет. Проблема на пути к серверу, а не в телефоне.' }
  if (smallOk && bigFail.length) return { tone: 'bad', title: 'Крупные данные обрываются по пути', text: 'Мелкие запросы проходят, а файлы застревают на первых килобайтах. Похоже, соединение с сервером режут по пути — это лечится переездом входа на российский хостинг.' }
  const slow = ok('down').find((r) => r.kb === 1024)
  if (slow && slow.state === 'ok' && slow.ms > 8000) return { tone: 'mid', title: 'Связь медленная, но работает', text: 'Всё доходит, просто долго — слабый сигнал. Фото загрузятся, приложение повторяет само.' }
  return { tone: 'good', title: 'Связь в порядке', text: 'Всё скачивается и отправляется.' }
})

function payload() {
  const c = (navigator as unknown as { connection?: { effectiveType?: string; downlink?: number; rtt?: number; type?: string } }).connection
  return {
    at: new Date().toISOString(), path: location.pathname,
    net: c ? { type: c.type, eff: c.effectiveType, down: c.downlink, rtt: c.rtt } : null, online: navigator.onLine,
    verdict: verdict.value?.title ?? '',
    rows: rows.map((r) => ({ t: r.kind, kb: r.kb, s: r.state, ms: r.ms, got: r.bytes })),
  }
}
async function report() {
  const body = JSON.stringify(payload())
  try {
    const r = await fetch('/api/diag/net', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, signal: timeoutSignal(15_000) })
    if (!r.ok) throw new Error()
    sent.value = 'ok'
    localStorage.removeItem('net-report')
  } catch {
    localStorage.setItem('net-report', body)  // отправится при следующем открытии страницы
    sent.value = 'later'
  }
}

const kbText = (b: number) => (b >= 1024 * 1024 ? (b / 1024 / 1024).toFixed(1) + ' МБ' : Math.round(b / 1024) + ' КБ')
const sec = (ms: number) => (ms < 1000 ? ms + ' мс' : (ms / 1000).toFixed(1) + ' с')

onMounted(() => {
  const left = localStorage.getItem('net-report')
  if (left) fetch('/api/diag/net', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: left })
    .then((r) => { if (r.ok) localStorage.removeItem('net-report') }).catch(() => {})
  run()
})
</script>

<template>
  <main class="pt-safe mx-auto max-w-md px-4 pb-28 pt-4">
    <h1 class="font-display text-2xl font-semibold">Проверка связи</h1>
    <p class="mt-1 text-sm muted">Запустите там, где плохо грузится (например, в холодильнике). Займёт до минуты, результат уйдёт разработчику.</p>

    <section v-if="verdict" class="card mt-4 p-4"
      :class="verdict.tone === 'good' ? 'ring-1 ring-emerald-300' : verdict.tone === 'mid' ? 'ring-1 ring-amber-300' : 'ring-1 ring-red-300'">
      <p class="font-semibold">{{ verdict.title }}</p>
      <p class="mt-1 text-sm muted">{{ verdict.text }}</p>
      <p class="mt-2 text-xs muted">{{ sent === 'ok' ? 'Результат отправлен.' : sent === 'later' ? 'Результат отправится, когда появится связь.' : '' }}</p>
    </section>

    <ul class="card mt-4 divide-y divide-wine-100/70 dark:divide-night-line">
      <li v-for="(r, i) in rows" :key="i" class="flex items-center gap-3 px-4 py-2.5 text-sm">
        <span class="grid h-6 w-6 shrink-0 place-items-center">
          <span v-if="r.state === 'run'" class="h-4 w-4 animate-spin rounded-full border-2 border-wine-200 border-t-wine-700" />
          <Icon v-else-if="r.state === 'ok'" name="check" :size="18" class="text-emerald-600" />
          <Icon v-else-if="r.state === 'fail'" name="x" :size="18" class="text-red-600" />
          <span v-else class="h-1.5 w-1.5 rounded-full bg-wine-200" />
        </span>
        <span class="min-w-0 flex-1">{{ r.label }}</span>
        <span class="shrink-0 tabular-nums muted">
          <template v-if="r.state === 'fail' && r.kind !== 'ping' && r.kind !== 'ctrl'">застряло на {{ kbText(r.bytes) }}</template>
          <template v-else-if="r.state === 'fail'">нет ответа</template>
          <template v-else-if="r.state === 'ok'">{{ sec(r.ms) }}</template>
          <template v-else-if="r.state === 'run' && r.bytes">{{ kbText(r.bytes) }}</template>
        </span>
      </li>
    </ul>

    <button class="btn-primary mt-4 h-12 w-full" :disabled="running" @click="run"><Icon name="refresh" :size="18" />{{ running ? 'Проверяем…' : 'Проверить ещё раз' }}</button>
  </main>
</template>
