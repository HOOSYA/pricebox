import { onUnmounted } from 'vue'
import { tokens } from '@/api/client'

export interface LiveEvent { order_id: number; kind: string }

/** Поток событий сервера (SSE через fetch — так можно передать токен в заголовке).
 *  Переподключается сам; при недоступности потока страница просто живёт на обычных запросах. */
export function useLive(path: string, staff: boolean, onEvent: (e: LiveEvent) => void) {
  let ctrl: AbortController | null = null
  let stopped = false
  let delay = 2000

  async function connect() {
    if (stopped) return
    const token = staff ? tokens.staff : tokens.customer
    if (!token) return
    ctrl = new AbortController()
    try {
      const res = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${token}`, Accept: 'text/event-stream' }, signal: ctrl.signal })
      if (!res.ok || !res.body) throw new Error(String(res.status))
      delay = 2000
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let i
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, i); buf = buf.slice(i + 2)
          for (const line of chunk.split('\n')) {
            if (!line.startsWith('data:')) continue
            try { onEvent(JSON.parse(line.slice(5).trim())) } catch { /* битое событие — пропускаем */ }
          }
        }
      }
    } catch { /* обрыв связи — переподключимся */ }
    if (!stopped) { setTimeout(connect, delay); delay = Math.min(delay * 2, 30000) }
  }

  // Вернулись на вкладку — сразу переподключаемся (мобильные браузеры рвут фоновые соединения)
  const onVisible = () => { if (document.visibilityState === 'visible') { ctrl?.abort() } }
  document.addEventListener('visibilitychange', onVisible)
  connect()
  onUnmounted(() => { stopped = true; ctrl?.abort(); document.removeEventListener('visibilitychange', onVisible) })
}
