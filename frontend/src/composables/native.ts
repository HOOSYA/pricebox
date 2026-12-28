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
  PushNotifications?: {
    checkPermissions: () => Promise<{ receive: string }>
    requestPermissions: () => Promise<{ receive: string }>
    register: () => Promise<void>
    unregister: () => Promise<void>
    createChannel: (o: { id: string; name: string; description?: string; importance?: number; visibility?: number; vibration?: boolean; lights?: boolean; lightColor?: string }) => Promise<void>
    addListener: (e: string, cb: (d: any) => void) => Promise<Listener>
  }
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
  installExternalLinks(router)
  initNativePush(router)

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

/** Внешние ссылки в приложении. У WebView нет отдельных окон: window.open и target=_blank открывали t.me прямо в нём,
 *  t.me перенаправлял на tg:// — WebView не умеет такую схему и показывал экран «Нет связи».
 *  Теперь: свои страницы — роутером, чужие (Telegram, MAX, WhatsApp, tel:, mailto:) — переходом, который оболочка
 *  перехватывает и отдаёт системе (откроется нужное приложение), а сама страница остаётся на месте. */
function installExternalLinks(router: Router) {
  const own = (u: URL) => /^https?:$/.test(u.protocol) && u.host === location.host
  const go = (raw: string) => {
    let u: URL
    try { u = new URL(raw, location.href) } catch { return }
    if (own(u)) {
      if (u.pathname.startsWith('/api/') || u.pathname.startsWith('/media/')) location.href = u.href  // файлы — как есть
      else router.push(u.pathname + u.search + u.hash)
    } else location.href = u.href
  }
  const orig = window.open.bind(window)
  window.open = ((url?: string | URL, target?: string, features?: string) => {
    if (!url) return orig(url, target, features)
    go(String(url))
    return null
  }) as typeof window.open
  document.addEventListener('click', (e) => {
    if (e.defaultPrevented || e.button !== 0) return
    const a = (e.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null
    if (!a || a.hasAttribute('download')) return
    let u: URL
    try { u = new URL(a.href, location.href) } catch { return }
    if (own(u) && a.target !== '_blank') return  // обычная ссылка внутри сайта
    e.preventDefault()
    go(u.href)
  })
}

// ---------------- Push в приложении Android (Firebase) ----------------
// Android: Firebase встраивается в сборку, только если при сборке был google-services.json — тогда оболочка добавляет
// «fcm» в User-Agent. Без него вызов register() уронил бы приложение, поэтому без метки push не включаем.
// iPhone: уведомления присылает сайт, добавленный на экран «Домой» (Web Push, push.ts). Приложение-оболочка iOS умеет
// передать токен Apple (метка «apns»), но без аккаунта Apple Developer прав на push у него нет — поэтому там не включаем.
const FCM_TOKEN = 'fcm-token'
const FCM_OFF = 'fcm-off'  // клиент сам выключил уведомления в профиле
const NO_APNS = 'apns-unavailable'
export const nativePushAvailable = () => isNativeApp() && !!plugins().PushNotifications &&
  nativePlatform() !== 'ios' && /\bfcm\b/.test(navigator.userAgent)  // iPhone — уведомления через сайт на экране «Домой» (Web Push)
/** iPhone: сборка без права на уведомления (установлена не из App Store / TestFlight) */
export const nativePushBlocked = () => nativePlatform() === 'ios' && !!localStorage.getItem(NO_APNS)
export const nativePushToken = () => localStorage.getItem(FCM_TOKEN)
let tokenWaiters: ((t: string | null) => void)[] = []
let synced = ''

/** Отправить токен устройства на сервер — уведомления приходят на аккаунт, в который вошли в приложении. */
export async function syncNativePush(force = false) {
  const tok = nativePushToken()
  const auth = localStorage.getItem('auth_token')
  if (!tok || !auth || localStorage.getItem(FCM_OFF)) return
  const key = tok + auth
  if (synced === key && !force) return
  synced = key
  const r = await fetch('/api/push/native', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth}` },
    body: JSON.stringify({ token: tok, platform: nativePlatform() ?? 'android' }) }).catch(() => null)
  if (!r?.ok) synced = ''
}

/** Разрешение и регистрация устройства. → токен или null (запрещено / ошибка). */
export async function nativePushEnable(): Promise<string | null> {
  const pn = plugins().PushNotifications
  if (!pn || !nativePushAvailable()) return null
  let perm = (await pn.checkPermissions()).receive
  if (perm !== 'granted' && perm !== 'denied') perm = (await pn.requestPermissions()).receive
  if (perm !== 'granted') return null
  localStorage.removeItem(FCM_OFF)
  const got = new Promise<string | null>((res) => { tokenWaiters.push(res); setTimeout(() => res(nativePushToken()), 15000) })
  await pn.register()
  const t = await got
  if (t) await syncNativePush(true)
  return t
}

/** Токен устройства для уведомлений управления (сотруднику): разрешение и регистрация, без включения клиентских. */
export async function nativePushRegister(): Promise<string | null> {
  const pn = plugins().PushNotifications
  if (!pn || !nativePushAvailable()) return null
  let perm = (await pn.checkPermissions()).receive
  if (perm !== 'granted' && perm !== 'denied') perm = (await pn.requestPermissions()).receive
  if (perm !== 'granted') return null
  const have = nativePushToken()
  if (have) return have
  const got = new Promise<string | null>((res) => { tokenWaiters.push(res); setTimeout(() => res(nativePushToken()), 15000) })
  await pn.register()
  return got
}

export async function nativePushDisable() {
  const tok = nativePushToken()
  localStorage.setItem(FCM_OFF, '1')
  synced = ''
  const auth = localStorage.getItem('auth_token')
  if (tok && auth) {
    await fetch('/api/push/unsubscribe', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth}` },
      body: JSON.stringify({ endpoint: nativePlatform() === 'ios' ? 'apns:' + tok.toLowerCase() : 'fcm:' + tok }) }).catch(() => {})
  }
}

export async function nativePushState(): Promise<'on' | 'off' | 'denied' | 'unsupported'> {
  const pn = plugins().PushNotifications
  if (!pn) return 'off'
  if (nativePushBlocked()) return 'unsupported'
  const perm = (await pn.checkPermissions()).receive
  if (perm === 'denied') return 'denied'
  return perm === 'granted' && nativePushToken() && !localStorage.getItem(FCM_OFF) ? 'on' : 'off'
}

function initNativePush(router: Router) {
  const pn = plugins().PushNotifications
  if (!pn || !nativePushAvailable()) return
  if (nativePlatform() !== 'ios') pn.createChannel({ id: 'orders', name: 'Заказы и сообщения', description: 'Статусы заказов, ответы менеджера, новые заказы',
    importance: 5, visibility: 1, vibration: true, lights: true, lightColor: '#7A1230' }).catch(() => {})
  pn.addListener('registration', ({ value }: { value: string }) => {
    localStorage.setItem(FCM_TOKEN, value)
    localStorage.removeItem(NO_APNS)
    tokenWaiters.forEach((w) => w(value)); tokenWaiters = []
    syncNativePush().catch(() => {})
  })
  pn.addListener('registrationError', (e: { error?: string }) => {
    if (nativePlatform() === 'ios' && /aps-environment|entitlement/i.test(e?.error ?? '')) localStorage.setItem(NO_APNS, '1')
    tokenWaiters.forEach((w) => w(null)); tokenWaiters = []
  })
  // Нажали на уведомление — открыть заказ / чат
  pn.addListener('pushNotificationActionPerformed', (a: { notification?: { data?: { url?: string } } }) => {
    const url = a?.notification?.data?.url
    if (!url) return
    try {
      const u = new URL(url, location.href)
      if (u.host === location.host) router.push(u.pathname + u.search + u.hash)
    } catch { /* битая ссылка */ }
  })
  // Пришло, пока приложение открыто: данные страниц и так обновляются сами — только лёгкая вибрация
  pn.addListener('pushNotificationReceived', () => nativeHaptic('light'))
  // Вход выполнен — регистрируем устройство (первый раз Android спросит разрешение), выход/смена аккаунта — заново
  const tick = () => {
    if (!localStorage.getItem('auth_token') || localStorage.getItem(FCM_OFF) || nativePushBlocked()) return
    pn.checkPermissions().then(({ receive }) => {
      if (receive === 'granted') { if (nativePushToken()) syncNativePush().catch(() => {}); else pn.register().catch(() => {}) }
      else if (receive !== 'denied' && !localStorage.getItem('fcm-asked')) {
        localStorage.setItem('fcm-asked', '1')
        nativePushEnable().catch(() => {})
      }
    }).catch(() => {})
  }
  // токен мог смениться — при каждом запуске регистрируемся заново (если разрешено)
  pn.checkPermissions().then(({ receive }) => { if (receive === 'granted' && !localStorage.getItem(FCM_OFF)) pn.register().catch(() => {}) }).catch(() => {})
  router.afterEach(() => setTimeout(tick, 1500))
}
