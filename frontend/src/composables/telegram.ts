import { nativeHaptic } from './native'
import { pageBg } from './brand'
/** Тонкая обёртка над Telegram Web Apps SDK (https://core.telegram.org/bots/webapps). */
interface TgWebApp {
  initData: string
  initDataUnsafe: { user?: { id: number; first_name?: string } }
  colorScheme: 'light' | 'dark'
  platform: string
  ready(): void
  expand(): void
  setHeaderColor(c: string): void
  setBackgroundColor(c: string): void
  onEvent(e: string, cb: () => void): void
  BackButton: { show(): void; hide(): void; onClick(cb: () => void): void; offClick(cb: () => void): void }
  HapticFeedback?: { impactOccurred(s: 'light' | 'medium'): void; notificationOccurred(t: 'success' | 'error'): void }
  disableVerticalSwipes?: () => void
  openTelegramLink?: (url: string) => void
  openLink?: (url: string, opts?: { try_instant_view?: boolean }) => void
}

declare global { interface Window { Telegram?: { WebApp?: TgWebApp } } }

export function tg(): TgWebApp | null {
  const w = window.Telegram?.WebApp
  return w && w.initData ? w : null // initData пуст, если страница открыта не из Telegram
}

export const isMiniApp = () => tg() !== null

export function waitForTelegram(timeout = 1500): Promise<TgWebApp | null> {
  return new Promise((resolve) => {
    const t0 = Date.now()
    const tick = () => {
      if (window.Telegram?.WebApp) return resolve(tg())
      if (Date.now() - t0 > timeout) return resolve(null)
      setTimeout(tick, 50)
    }
    tick()
  })
}

export function haptic(kind: 'light' | 'success' | 'error' = 'light') {
  const h = tg()?.HapticFeedback
  if (!h) { nativeHaptic(kind); return }
  if (kind === 'light') h.impactOccurred('light')
  else h.notificationOccurred(kind)
}

export function setupMiniApp(isDark: boolean) {
  const w = tg()
  if (!w) return
  w.ready()
  w.expand()
  w.disableVerticalSwipes?.()
  const bg = pageBg(isDark)
  try { w.setHeaderColor(bg); w.setBackgroundColor(bg) } catch { /* старые клиенты */ }
}

/** Открыть ссылку t.me: внутри Telegram — без выхода из Mini App, в браузере — в новой вкладке. */
export function openLink(url: string) {
  const w = tg()
  if (w?.openTelegramLink && url.startsWith('https://t.me/')) return w.openTelegramLink(url)
  if (!window.open(url, '_blank', 'noopener')) location.href = url
}

/** Мини-приложение MAX (мост st.max.ru подключается в index.html) */
function maxApp(): { initData?: string; openLink?: (url: string) => void } | null {
  const w = (window as unknown as { WebApp?: { initData?: string; openLink?: (url: string) => void } }).WebApp
  return w && w.initData ? w : null
}

/** Номер для ссылки tel: — только «+» и цифры */
export const telHref = (phone: string) => 'tel:' + phone.replace(/[^\d+]/g, '')

/**
 * Позвонить. Встроенные браузеры Telegram и MAX не пропускают ссылки tel: — там открываем
 * нашу страницу /call во внешнем браузере, а уже он передаёт номер в звонилку телефона.
 * В обычном браузере работает сама ссылка tel: (обработчик ничего не делает).
 */
export function callTo(e: Event, phone: string) {
  const w = tg()
  const m = maxApp()
  const opener = w?.openLink ? (u: string) => w.openLink!(u) : m?.openLink ? (u: string) => m.openLink!(u) : null
  if (!opener) return
  e.preventDefault()
  opener(`${location.origin}/call?n=${encodeURIComponent(phone.replace(/[^\d+]/g, ''))}`)
}

/** Сайт открыт внутри мини-приложения Telegram или MAX */
export const inMessenger = () => isMiniApp() || maxApp() !== null
