// Состояние связи для маленького индикатора «Нет сети». Браузер сообщает о пропаже сети (offline), но в холодильнике
// с «одной палкой» сеть формально есть, а запросы не проходят — поэтому учитываем и неудачные запросы к серверу:
// запрос упал по сети → «связь плохая», первый успешный → всё хорошо.
import { ref, watch } from 'vue'
import { timeoutSignal } from '@/api/compat'

export const netDown = ref(typeof navigator !== 'undefined' && navigator.onLine === false)

let fails = 0
export function noteNet(ok: boolean) {
  if (ok) { fails = 0; netDown.value = false; return }
  fails++
  netDown.value = true
}

// Пока связи нет — раз в 8 с тихо проверяем сервер, чтобы плашка исчезла сама, даже если экран ничего не грузит.
let probe: number | undefined
async function check() {
  try {
    const r = await fetch('/api/health', { cache: 'no-store', signal: timeoutSignal(6000) })
    if (r.ok) noteNet(true)
  } catch { /* всё ещё нет */ }
}
watch(netDown, (d) => {
  clearInterval(probe)
  if (d) probe = window.setInterval(() => { if (document.visibilityState === 'visible') check() }, 8000)
}, { immediate: true })

if (typeof window !== 'undefined') {
  window.addEventListener('offline', () => (netDown.value = true))
  window.addEventListener('online', () => { check() })
}
