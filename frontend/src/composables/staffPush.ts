import { ref } from 'vue'
import { api } from '@/api/client'
import { adminApi } from '@/api/admin'
import { nativePlatform, nativePushAvailable, nativePushRegister, nativePushToken } from './native'
import { b64ToBytes, isIOS, isStandalone, registration, STAFF_PUSH, toB64, type PushState } from './push'

/** Уведомления управления на это устройство (сотруднику): новые заказы и сообщения клиентов — даже без Telegram.
 *  Подписка браузера (или токен приложения) та же, что у клиентских уведомлений, — сервер помечает её сотрудником. */
const state = ref<PushState>('off')
const busy = ref(false)
const error = ref('')
const devices = ref(0)
const email = ref(false)

async function endpoint(): Promise<string | null> {
  if (nativePushAvailable()) {
    const t = nativePushToken()
    return t ? (nativePlatform() === 'ios' ? 'apns:' + t.toLowerCase() : 'fcm:' + t) : null
  }
  const sub = await (await registration())?.pushManager.getSubscription()
  return sub?.endpoint ?? null
}

async function refresh() {
  if (!nativePushAvailable()) {
    if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
      state.value = isIOS() && !isStandalone() ? 'ios-install' : 'unsupported'
      return
    }
    if (Notification.permission === 'denied') { state.value = 'denied'; return }
  }
  const r = await adminApi<{ on: boolean; devices: number; email: boolean }>('/admin/me/push/state', { method: 'POST', body: { endpoint: await endpoint() } })
  devices.value = r.devices; email.value = r.email
  state.value = r.on ? 'on' : 'off'
}

async function enable() {
  busy.value = true; error.value = ''
  try {
    let r: { on: boolean; devices: number }
    if (nativePushAvailable()) {
      const t = await nativePushRegister()
      if (!t) { state.value = 'denied'; return }
      r = await adminApi('/admin/me/push/native', { method: 'POST', body: { token: t, platform: nativePlatform() ?? 'android' } })
    } else {
      const perm = await Notification.requestPermission()
      if (perm !== 'granted') { state.value = perm === 'denied' ? 'denied' : 'off'; return }
      const reg = await registration()
      if (!reg) throw new Error('Приложение ещё загружается — попробуйте через минуту')
      const { key } = await api<{ key: string }>('/push/key')
      let sub = await reg.pushManager.getSubscription()
      if (sub && toB64(sub.options.applicationServerKey) !== key) { await sub.unsubscribe(); sub = null }
      sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) })
      r = await adminApi('/admin/me/push/subscribe', { method: 'POST', body: {
        endpoint: sub.endpoint, p256dh: toB64(sub.getKey('p256dh')), auth: toB64(sub.getKey('auth')), user_agent: navigator.userAgent.slice(0, 300),
      } })
    }
    localStorage.setItem(STAFF_PUSH, '1')
    state.value = r.on ? 'on' : 'off'; devices.value = r.devices
    adminApi('/admin/me/push/test', { method: 'POST' }).catch(() => {})
  } catch (e) {
    error.value = (e as Error).message || 'Не удалось включить уведомления'
  } finally { busy.value = false }
}

async function disable() {
  busy.value = true; error.value = ''
  try {
    const r = await adminApi<{ devices: number }>('/admin/me/push/unsubscribe', { method: 'POST', body: { endpoint: await endpoint() } })
    localStorage.removeItem(STAFF_PUSH)
    state.value = 'off'; devices.value = r.devices
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}

export function useStaffPush() {
  refresh().catch(() => {})
  return { state, busy, error, devices, email, enable, disable, refresh }
}
