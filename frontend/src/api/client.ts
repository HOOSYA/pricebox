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

export async function api<T>(
  path: string,
  opts: { method?: string; body?: unknown; query?: Query; staff?: boolean; signal?: AbortSignal } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = opts.staff ? tokens.staff : tokens.customer
  if (token) headers.Authorization = `Bearer ${token}`
  let body: BodyInit | undefined
  if (opts.body instanceof FormData) body = opts.body
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  const res = await fetch(`/api${path}${qs(opts.query)}`, { method: opts.method ?? 'GET', headers, body, signal: opts.signal })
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
