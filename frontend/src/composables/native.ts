// Нативное приложение (Capacitor, Android; позже iOS): сайт открыт внутри оболочки, плагины — через window.Capacitor.
// Ничего не импортируем из @capacitor/* — мост внедряет оболочка, в браузере этот код просто не срабатывает.
import type { Router } from 'vue-router'

type Listener = { remove: () => Promise<void> }
type Plugins = {
  App?: { addListener: (e: string, cb: (d: any) => void) => Promise<Listener>; minimizeApp: () => Promise<void>; getInfo: () => Promise<{ version: string; build: string }> }
  StatusBar?: { setStyle: (o: { style: 'DARK' | 'LIGHT' }) => Promise<void>; setBackgroundColor: (o: { color: string }) => Promise<void>; setOverlaysWebView: (o: { overlay: boolean }) => Promise<void> }
  Haptics?: { impact: (o: { style: 'LIGHT' | 'MEDIUM' | 'HEAVY' }) => Promise<void>; notification: (o: { type: 'SUCCESS' | 'WARNING' | 'ERROR' }) => Promise<void> }
  SplashScreen?: { hide: () => Promise<void> }
  Filesystem?: { writeFile: (o: { path: string; data: string; directory: string }) => Promise<{ uri: string }> }
  Share?: { share: (o: { title?: string; url?: string; dialogTitle?: string }) => Promise<void> }
}
type Cap = { isNativePlatform?: () => boolean; getPlatform?: () => string; Plugins: Plugins }
const cap = (): Cap | undefined => (window as unknown as { Capacitor?: Cap }).Capacitor

export const isNativeApp = () => !!cap()?.isNativePlatform?.()
export const nativePlatform = () => (isNativeApp() ? cap()!.getPlatform?.() ?? 'android' : null)
export const plugins = (): Plugins => cap()?.Plugins ?? {}

export function nativeHaptic(kind: 'light' | 'success' | 'error' | 'warning' = 'light') {
  const h = plugins().Haptics
  if (!h) return false
  if (kind === 'light') h.impact({ style: 'LIGHT' }).catch(() => {})
  else h.notification({ type: kind.toUpperCase() as 'SUCCESS' | 'ERROR' | 'WARNING' }).catch(() => {})
  return true
}

/** Скачивание файла (выгрузка в Excel и т. п.): в приложении нет загрузок браузера — сохраняем и открываем «Поделиться» */
export async function nativeSaveFile(blob: Blob, name: string): Promise<boolean> {
  const { Filesystem, Share } = plugins()
  if (!Filesystem || !Share) return false
  const data = await new Promise<string>((res, rej) => {
    const r = new FileReader(); r.onload = () => res(String(r.result).split(',')[1] ?? ''); r.onerror = rej; r.readAsDataURL(blob)
  })
  const { uri } = await Filesystem.writeFile({ path: name.replace(/[\\/:*?"<>|]/g, '_'), data, directory: 'CACHE' })
  await Share.share({ title: name, url: uri, dialogTitle: 'Сохранить или отправить файл' })
  return true
}

function syncStatusBar() {
  const sb = plugins().StatusBar
  if (!sb) return
  const dark = document.documentElement.classList.contains('dark')
  sb.setOverlaysWebView({ overlay: false }).catch(() => {})
  sb.setBackgroundColor({ color: dark ? '#1a1214' : '#FBF7F5' }).catch(() => {})
  sb.setStyle({ style: dark ? 'DARK' : 'LIGHT' }).catch(() => {})
}

export function initNative(router: Router) {
  if (!isNativeApp()) return
  document.documentElement.classList.add('native-app')
  // Строка состояния в цвет темы (и при переключении темы)
  syncStatusBar()
  new MutationObserver(syncStatusBar).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
  plugins().SplashScreen?.hide().catch(() => {})

  const app = plugins().App
  if (!app) return
  // Кнопка «Назад» Android: закрыть шторку → назад по истории → свернуть приложение (не закрывать — корзина и вход сохраняются)
  app.addListener('backButton', ({ canGoBack }: { canGoBack: boolean }) => {
    if (document.documentElement.classList.contains('sheet-open') || document.querySelector('[role="dialog"]')) {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      return
    }
    const root = ['/', '/admin', '/admin/warehouse'].includes(router.currentRoute.value.path)
    if (canGoBack && !root) router.back()
    else app.minimizeApp().catch(() => {})
  })
  // Ссылки tsvetomania-opt.ru/... (приглашения, письма) — открыть нужную страницу внутри приложения
  app.addListener('appUrlOpen', ({ url }: { url: string }) => {
    try {
      const u = new URL(url)
      if (u.host === location.host) router.push(u.pathname + u.search + u.hash)
    } catch { /* не наша ссылка */ }
  })
  // Возврат в приложение — обновить данные страницы (как при возврате во вкладку)
  app.addListener('resume', () => document.dispatchEvent(new Event('visibilitychange')))
}
