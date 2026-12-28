export class ApiError extends Error {
  constructor(public status: number, message: string, public data: any = null) { super(message) }
}

const TOKEN_KEY = 'auth_token'
const STAFF_KEY = 'staff_token'

export const tokens = {
  get customer() { return localStorage.getItem(TOKEN_KEY) },
  set customer(v: string | null) { v ? localStorage.setItem(TOKEN_KEY, v) : localStorage.removeItem(TOKEN_KEY) },
  get staff() { return sessionStorage.getItem(STAFF_KEY) },
  set staff(v: string | null) { v ? sessionStorage.setItem(STAFF_KEY, v) : sessionStorage.removeItem(STAFF_KEY) },
}

/** Метка этого браузера (случайная, хранится только здесь). По ней сервер узнаёт «знакомое устройство»: вход через бота
 *  на устройство, где вы уже входили, выполняется сразу, а на чужое — только по кнопке в Telegram (защита от фишинга). */
const DEVICE_KEY = 'fd_device'
export function deviceId(): string {
  try {
    let d = localStorage.getItem(DEVICE_KEY)
    if (!d || !/^[A-Za-z0-9_-]{16,64}$/.test(d)) {
      const b = new Uint8Array(18)
      crypto.getRandomValues(b)
      d = btoa(String.fromCharCode(...b)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
      localStorage.setItem(DEVICE_KEY, d)
    }
    return d
  } catch { return '' }
}

type Query = Record<string, string | number | boolean | undefined | null | (string | number)[]>

function qs(params?: Query) {
  if (!params) return ''
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, String(x)))
    else sp.append(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ''
}

import { noteNet } from '@/composables/network'

export const OFFLINE = 'Нет связи с сервером — проверьте интернет и попробуйте ещё раз'

/** Сбой связи (запрос не дошёл или ответ потерян), а не отказ сервера */
export const isOffline = (e: unknown) => e instanceof ApiError && e.status === 0

export { timeoutSignal } from './compat'

/** Ключ повтора: один и тот же у повторных попыток одного действия — сервер не создаст дубль */
export function newKey(): string {
  const r = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : ''
  return (r || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`).replace(/[^A-Za-z0-9_-]/g, '')
}

/** fetch с ограничением по времени: на плохой связи запрос иначе «висит» бесконечно, и спасал только перезапуск.
 *  Отмена снаружи (signal) пробрасывается как есть, истёкшее время — как ошибка сети. */
async function fetchT(url: string, init: RequestInit, ms: number, outer?: AbortSignal): Promise<Response> {
  const ctrl = new AbortController()
  const onAbort = () => ctrl.abort()
  if (outer?.aborted) ctrl.abort()
  outer?.addEventListener('abort', onAbort)
  const t = setTimeout(() => ctrl.abort(), ms)
  try {
    const r = await fetch(url, { ...init, signal: ctrl.signal })
    noteNet(true)
    return r
  } catch (e) {
    if (outer?.aborted) throw e
    noteNet(false)
    throw new ApiError(0, OFFLINE)
  } finally {
    clearTimeout(t)
    outer?.removeEventListener('abort', onAbort)
  }
}

/** Сессия управления истекла: если на сайте выполнен вход, тихо получаем новую (как кнопка «Управление»).
 *  Один запрос на все одновременно упавшие. */
let reSwitching: Promise<boolean> | null = null
function reSwitchStaff(): Promise<boolean> {
  const customer = tokens.customer
  if (!customer) return Promise.resolve(false)
  reSwitching ??= fetchT('/api/admin/auth/switch', {
    method: 'POST', headers: { Accept: 'application/json', Authorization: `Bearer ${customer}` },
  }, 15_000)
    .then(async (r) => {
      if (!r.ok) return false
      const j = await r.json().catch(() => null)
      if (!j?.token) return false
      tokens.staff = j.token
      return true
    })
    .catch(() => false)
    .finally(() => { setTimeout(() => { reSwitching = null }, 0) })
  return reSwitching
}

/** Запрос управления, на который 401 значит «сессия сотрудника недействительна» (а не «неверный пароль») */
const staffSession = (path: string) => path.startsWith('/admin/') && !path.startsWith('/admin/auth/login')

export async function api<T>(
  path: string,
  opts: {
    method?: string; body?: unknown; query?: Query; staff?: boolean; signal?: AbortSignal; timeout?: number
    /** Ключ повтора (заголовок Idempotency-Key): с ним изменение можно безопасно повторить при обрыве */
    idem?: string
    /** Повторить изменение один раз при обрыве — только если повтор не создаст дубль (статус, ключ в теле) */
    retry?: boolean
    /** внутреннее: повтор после обновления сессии управления */
    again?: boolean
  } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (opts.idem) headers['Idempotency-Key'] = opts.idem
  const dev = deviceId()
  if (dev) headers['X-Device'] = dev
  const token = opts.staff ? tokens.staff : tokens.customer
  if (token) headers.Authorization = `Bearer ${token}`
  let body: BodyInit | undefined
  if (opts.body instanceof FormData) body = opts.body
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  const method = opts.method ?? 'GET'
  const url = `/api${path}${qs(opts.query)}`
  const init: RequestInit = { method, headers, body }
  let res!: Response
  if (method === 'GET') {
    // Чтение безопасно повторить: связь моргнула или сервер обновляется (502, 503 с Retry-After от nginx) —
    // до 3 повторов; каждая попытка ограничена по времени. Свои 503 API (без Retry-After) — сразу ошибка
    for (let attempt = 0; ; attempt++) {
      try {
        res = await fetchT(url, init, (opts.timeout ?? 12_000) * (attempt ? 2 : 1), opts.signal)
        const restarting = res.status === 502 || (res.status === 503 && res.headers.has('Retry-After'))
        if (attempt >= 3 || !restarting) break
      } catch (e) {
        if (!(e instanceof ApiError) || attempt >= 3 || opts.signal?.aborted) throw e
      }
      await new Promise((r) => setTimeout(r, 1500 * (attempt + 1)))
      if (opts.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    }
  } else {
    // Изменения сами повторяем только с ключом повтора (иначе заказ или сообщение могли уже уйти — будет дубль)
    const ms = opts.timeout ?? (body instanceof FormData ? 180_000 : 30_000)
    try { res = await fetchT(url, init, ms, opts.signal) } catch (e) {
      if (!(opts.idem || opts.retry) || !(e instanceof ApiError) || opts.signal?.aborted) throw e
      await new Promise((r) => setTimeout(r, 1500))
      res = await fetchT(url, init, ms, opts.signal)
    }
  }
  if (res.status === 401 && opts.staff && token && !opts.again && staffSession(path)) {
    // Запрос отклонён до выполнения — повтор с новой сессией безопасен и для изменений
    if ((tokens.staff && tokens.staff !== token) || await reSwitchStaff()) return api<T>(path, { ...opts, again: true })
    if (tokens.staff === token) tokens.staff = null
    window.dispatchEvent(new Event('staff-expired'))
  }
  if (!res.ok) {
    let msg = `Ошибка ${res.status}`
    let data: any = null
    try {
      const j = await res.json()
      if (typeof j.detail === 'string') msg = j.detail
      else if (Array.isArray(j.detail)) msg = 'Проверьте правильность заполнения полей'
      else if (j.detail && typeof j.detail === 'object') { data = j.detail; msg = j.detail.message || msg }
    } catch { /* not json */ }
    if (res.status === 429 && msg.startsWith('Ошибка')) msg = 'Слишком много запросов, попробуйте чуть позже'
    throw new ApiError(res.status, msg, data)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

/** Загрузка файлов с процентом (fetch не умеет показывать прогресс отправки). onProgress — 0…100. */
export function upload<T>(path: string, form: FormData, opts: { staff?: boolean; onProgress?: (pct: number) => void; signal?: AbortSignal } = {}): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `/api${path}`)
    const token = opts.staff ? tokens.staff : tokens.customer
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.timeout = 300_000
    // Зависание: на слабом сигнале отправка может встать и молча ждать 5 минут. Нет движения 40 с — обрываем,
    // это «нет связи», и очередь фото повторит сама.
    let stalled = false
    let watchdog = window.setTimeout(() => { stalled = true; xhr.abort() }, 40_000)
    const alive = () => { clearTimeout(watchdog); watchdog = window.setTimeout(() => { stalled = true; xhr.abort() }, 40_000) }
    xhr.upload.onprogress = (e) => { alive(); if (e.lengthComputable) opts.onProgress?.(Math.min(100, Math.round((e.loaded / e.total) * 100))) }
    xhr.upload.onload = () => { clearTimeout(watchdog); watchdog = window.setTimeout(() => { stalled = true; xhr.abort() }, 90_000) }  // сервер обрабатывает фото
    xhr.onloadend = () => clearTimeout(watchdog)
    xhr.onload = () => {
      noteNet(true)
      let j: any = null
      try { j = JSON.parse(xhr.responseText) } catch { /* не json */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(j as T)
      const msg = typeof j?.detail === 'string' ? j.detail : j?.detail?.message || `Ошибка ${xhr.status}`
      reject(new ApiError(xhr.status, msg, typeof j?.detail === 'object' ? j.detail : null))
    }
    xhr.onerror = xhr.ontimeout = () => { noteNet(false); reject(new ApiError(0, OFFLINE)) }
    xhr.onabort = () => { if (stalled) { noteNet(false); reject(new ApiError(0, OFFLINE)) } else reject(new DOMException('Отменено', 'AbortError')) }
    opts.signal?.addEventListener('abort', () => xhr.abort())
    xhr.send(form)
  })
}
