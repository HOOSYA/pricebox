import { ref } from 'vue'
import { api } from '@/api/client'
import { isNativeApp, nativePushAvailable, nativePushDisable, nativePushEnable, nativePushState } from './native'

/** Push-уведомления на это устройство (сайт или установленное приложение). */
export type PushState = 'unsupported' | 'ios-install' | 'denied' | 'off' | 'on'

const state = ref<PushState>('off')
/** На этом устройстве включены уведомления управления (staffPush.ts) */
export const STAFF_PUSH = 'staff-push'
const busy = ref(false)
const error = ref('')

export const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
export const isStandalone = () => isNativeApp() || matchMedia('(display-mode: standalone)').matches || (navigator as unknown as { standalone?: boolean }).standalone === true

export function b64ToBytes(s: string): Uint8Array {
  const pad = '='.repeat((4 - (s.length % 4)) % 4)
  const raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, (c) => c.charCodeAt(0))
}
export const toB64 = (buf: ArrayBuffer | null) => (buf ? btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') : '')

export async function registration(): Promise<ServiceWorkerRegistration | null> {
  if (!('serviceWorker' in navigator)) return null
  return (await navigator.serviceWorker.getRegistration()) ?? (await navigator.serviceWorker.ready)
}

export async function refreshPush() {
  if (nativePushAvailable()) { state.value = await nativePushState(); return }
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    // iPhone: push работает только у сайта, добавленного на экран «Домой»
    state.value = isIOS() && !isStandalone() ? 'ios-install' : 'unsupported'
    return
  }
  if (Notification.permission === 'denied') { state.value = 'denied'; return }
  const reg = await registration()
  const sub = await reg?.pushManager.getSubscription()
  state.value = sub && Notification.permission === 'granted' ? 'on' : 'off'
}

export async function enablePush() {
  busy.value = true; error.value = ''
  if (nativePushAvailable()) {
    try {
      const t = await nativePushEnable()
      state.value = t ? 'on' : await nativePushState()
      if (!t && state.value !== 'denied' && state.value !== 'unsupported') error.value = 'Не удалось включить уведомления — попробуйте ещё раз'
      if (t) api('/push/test', { method: 'POST' }).catch(() => {})
    } catch (e) { error.value = (e as Error).message || 'Не удалось включить уведомления' } finally { busy.value = false }
    return
  }
  try {
    const perm = await Notification.requestPermission()
    if (perm !== 'granted') { state.value = perm === 'denied' ? 'denied' : 'off'; return }
    const reg = await registration()
    if (!reg) throw new Error('Приложение ещё загружается — попробуйте через минуту')
    const { key } = await api<{ key: string }>('/push/key')
    let sub = await reg.pushManager.getSubscription()
    // ключ сервера сменился — старая подписка не годится
    if (sub && toB64(sub.options.applicationServerKey) !== key) { await sub.unsubscribe(); sub = null }
    sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) })
    await api('/push/subscribe', { method: 'POST', body: {
      endpoint: sub.endpoint, p256dh: toB64(sub.getKey('p256dh')), auth: toB64(sub.getKey('auth')), user_agent: navigator.userAgent.slice(0, 300),
    } })
    state.value = 'on'
    api('/push/test', { method: 'POST' }).catch(() => {})
  } catch (e) {
    error.value = (e as Error).message || 'Не удалось включить уведомления'
  } finally { busy.value = false }
}

export async function disablePush() {
  busy.value = true; error.value = ''
  if (nativePushAvailable()) {
    try { await nativePushDisable(); state.value = 'off' } finally { busy.value = false }
    return
  }
  try {
    const sub = await (await registration())?.pushManager.getSubscription()
    if (sub) {
      await api('/push/unsubscribe', { method: 'POST', body: { endpoint: sub.endpoint } }).catch(() => {})
      // на этом же устройстве включены уведомления управления (сотрудник) — подписку браузера не снимаем
      if (!localStorage.getItem(STAFF_PUSH)) await sub.unsubscribe()
    }
    state.value = 'off'
  } finally { busy.value = false }
}

/** Кнопка «Установить приложение» (Android/Chrome): событие приходит один раз — запоминаем его. */
type InstallEvent = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> }
export const installEvent = ref<InstallEvent | null>(null)
if (typeof window !== 'undefined') {
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installEvent.value = e as InstallEvent })
  window.addEventListener('appinstalled', () => { installEvent.value = null })
}
export async function install() {
  const e = installEvent.value
  if (!e) return
  await e.prompt()
  await e.userChoice.catch(() => null)
  installEvent.value = null
}

export function usePush() {
  refreshPush().catch(() => {})
  return { state, busy, error, enable: enablePush, disable: disablePush, isIOS, isStandalone, installEvent, install }
}
