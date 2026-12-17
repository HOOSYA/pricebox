import { onUnmounted } from 'vue'
import { tokens } from '@/api/client'

export interface LiveEvent { order_id: number; kind: string }
type Handler = (e: LiveEvent) => void

/** Поток событий сервера (SSE через fetch — так можно передать токен в заголовке).
 *  Одно соединение на поток: меню, страница и чат админки слушают его вместе (раньше — по своему каждый).
 *  Переподключается сам; после обрыва подписчики получают событие kind='reconnect' и перечитывают данные. */
class Hub {
  handlers = new Set<Handler>()
  ctrl: AbortController | null = null
  delay = 2000
  broken = false
  watchdog: ReturnType<typeof setTimeout> | undefined
  retry: ReturnType<typeof setTimeout> | undefined
  constructor(public path: string, public staff: boolean) {}

  emit(e: LiveEvent) { for (const h of [...this.handlers]) { try { h(e) } catch { /* ошибка подписчика не рвёт поток */ } } }
  // Сервер шлёт ping раз в 25 с; тишина дольше — соединение «зависло» (плохая связь), рвём и подключаемся заново
  feed() { clearTimeout(this.watchdog); this.watchdog = setTimeout(() => this.ctrl?.abort(), 60_000) }
  /** Переподключиться сейчас (вернулись в приложение, появилась сеть) */
  kick() { this.delay = 500; if (this.ctrl) this.ctrl.abort(); else if (this.retry) { clearTimeout(this.retry); this.connect() } }

  async connect() {
    this.retry = undefined
    if (!this.handlers.size) return
    const token = this.staff ? tokens.staff : tokens.customer
    if (!token) return
    const ctrl = (this.ctrl = new AbortController())
    try {
      const res = await fetch(`/api${this.path}`, { headers: { Authorization: `Bearer ${token}`, Accept: 'text/event-stream' }, signal: ctrl.signal })
      if (!res.ok || !res.body) throw new Error(String(res.status))
      this.delay = 2000
      this.feed()
      if (this.broken) { this.broken = false; this.emit({ order_id: -1, kind: 'reconnect' }) }
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        this.feed()
        buf += dec.decode(value, { stream: true })
        let i
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, i); buf = buf.slice(i + 2)
          for (const line of chunk.split('\n')) {
            if (!line.startsWith('data:')) continue
            try { this.emit(JSON.parse(line.slice(5).trim())) } catch { /* битое событие — пропускаем */ }
          }
        }
      }
    } catch { /* обрыв связи — переподключимся */ }
    clearTimeout(this.watchdog)
    if (this.ctrl === ctrl) this.ctrl = null
    if (!this.handlers.size) return
    this.broken = true
    this.retry = setTimeout(() => this.connect(), this.delay)
    this.delay = Math.min(this.delay * 2, 30000)
  }

  add(h: Handler) {
    this.handlers.add(h)
    if (this.handlers.size === 1 && !this.ctrl && !this.retry) { this.broken = false; this.connect() }
  }
  remove(h: Handler) {
    this.handlers.delete(h)
    if (!this.handlers.size) { clearTimeout(this.retry); this.retry = undefined; clearTimeout(this.watchdog); this.ctrl?.abort() }
  }
}

const hubs = new Map<string, Hub>()
let wired = false
function wire() {
  if (wired) return
  wired = true
  // Мобильные браузеры рвут фоновые соединения: вернулись в приложение или появилась сеть — сразу переподключаемся
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') hubs.forEach((h) => h.kick()) })
  window.addEventListener('online', () => hubs.forEach((h) => h.kick()))
}

export function useLive(path: string, staff: boolean, onEvent: Handler) {
  wire()
  const key = `${staff ? 's' : 'c'}:${path}`
  let hub = hubs.get(key)
  if (!hub) { hub = new Hub(path, staff); hubs.set(key, hub) }
  const h = hub
  h.add(onEvent)
  onUnmounted(() => h.remove(onEvent))
}
