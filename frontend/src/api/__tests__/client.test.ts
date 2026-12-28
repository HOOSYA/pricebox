import { beforeEach, describe, expect, it, vi } from 'vitest'

// Сеть не трогаем в тестах клиента: иначе noteNet(false) включил бы интервал проверки связи.
vi.mock('@/composables/network', () => ({ noteNet: vi.fn() }))

type ClientModule = typeof import('@/api/client')

let api: ClientModule['api']
let tokens: ClientModule['tokens']
let ApiError: ClientModule['ApiError']

beforeEach(async () => {
  vi.resetModules()
  const mod = await import('@/api/client')
  api = mod.api
  tokens = mod.tokens
  ApiError = mod.ApiError
  localStorage.clear()
  sessionStorage.clear()
  vi.useFakeTimers()
})

/** Минимальный объект ответа — как Response, но без зависимости от глобального fetch */
function res(status: number, body?: unknown, headers: Record<string, string> = {}): Response {
  const h = new Map(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]))
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: {
      has: (k: string) => h.has(k.toLowerCase()),
      get: (k: string) => h.get(k.toLowerCase()) ?? null,
    },
    json: async () => body,
  } as unknown as Response
}

/** Гонит таймеры (задержки повторов) вперёд, пока обещание не уляжется */
async function drive<T>(p: Promise<T>, maxMs = 60_000): Promise<T> {
  let settled = false
  p.then(() => { settled = true }, () => { settled = true })
  let elapsed = 0
  while (!settled && elapsed < maxMs) {
    await vi.advanceTimersByTimeAsync(100)
    elapsed += 100
  }
  return p
}

function authOf(init: RequestInit | undefined): string | undefined {
  return (init?.headers as Record<string, string> | undefined)?.Authorization
}

describe('api() — повтор при обрыве сети', () => {
  it('GET повторяется при обрыве сети и доходит до ответа', async () => {
    const fetchMock = vi
      .fn<() => Promise<Response>>()
      .mockRejectedValueOnce(new TypeError('network error'))
      .mockRejectedValueOnce(new TypeError('network error'))
      .mockResolvedValueOnce(res(200, { ok: true }))
    vi.stubGlobal('fetch', fetchMock)

    const p = api('/catalog/flowers')
    await expect(drive(p)).resolves.toEqual({ ok: true })
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('GET после исчерпания повторов падает с ошибкой сети', async () => {
    const fetchMock = vi.fn<() => Promise<Response>>().mockRejectedValue(new TypeError('network error'))
    vi.stubGlobal('fetch', fetchMock)

    const p = api('/catalog/flowers')
    await expect(drive(p)).rejects.toThrow(ApiError)
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  it('POST без idem/retry не повторяется при обрыве', async () => {
    const fetchMock = vi.fn<() => Promise<Response>>().mockRejectedValue(new TypeError('network error'))
    vi.stubGlobal('fetch', fetchMock)

    const p = api('/orders', { method: 'POST', body: { name: 'x' } })
    await expect(drive(p)).rejects.toThrow(ApiError)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('POST с retry: true повторяется один раз при обрыве', async () => {
    const fetchMock = vi
      .fn<() => Promise<Response>>()
      .mockRejectedValueOnce(new TypeError('network error'))
      .mockResolvedValueOnce(res(200, { ok: true }))
    vi.stubGlobal('fetch', fetchMock)

    const p = api('/orders', { method: 'POST', body: { name: 'x' }, retry: true })
    await expect(drive(p)).resolves.toEqual({ ok: true })
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})

describe('api() — 401 на запрос управления', () => {
  it('получает новую сессию и повторяет запрос с новым токеном', async () => {
    tokens.customer = 'customer-token'
    tokens.staff = 'old-staff-token'

    const calls: Array<{ url: string; auth?: string }> = []
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, auth: authOf(init) })
      if (url === '/api/admin/auth/switch') return Promise.resolve(res(200, { token: 'new-staff-token' }))
      if (authOf(init) === 'Bearer new-staff-token') return Promise.resolve(res(200, { ok: true }))
      return Promise.resolve(res(401, { detail: 'expired' }))
    })
    vi.stubGlobal('fetch', fetchMock)

    const p = api('/admin/orders', { staff: true })
    await expect(drive(p)).resolves.toEqual({ ok: true })

    expect(calls.map((c) => c.url)).toEqual([
      '/api/admin/orders',
      '/api/admin/auth/switch',
      '/api/admin/orders',
    ])
    expect(calls[0].auth).toBe('Bearer old-staff-token')
    expect(calls[1].auth).toBe('Bearer customer-token')
    expect(calls[2].auth).toBe('Bearer new-staff-token')
    expect(tokens.staff).toBe('new-staff-token')
  })

  it('несколько одновременных 401 — только один switch', async () => {
    tokens.customer = 'customer-token'
    tokens.staff = 'old-staff-token'

    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/admin/auth/switch') return Promise.resolve(res(200, { token: 'new-staff-token' }))
      return Promise.resolve(res(401, { detail: 'expired' }))
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(drive(Promise.all([
      api('/admin/orders', { staff: true }),
      api('/admin/users', { staff: true }),
    ]))).rejects.toThrow(ApiError)

    const switches = fetchMock.mock.calls.filter(([u]) => u === '/api/admin/auth/switch')
    expect(switches).toHaveLength(1)
  })

  it('если switch не удался — staff очищается и событие staff-expired', async () => {
    tokens.customer = 'customer-token'
    tokens.staff = 'old-staff-token'

    const fetchMock = vi.fn((url: string) =>
      url === '/api/admin/auth/switch'
        ? Promise.resolve(res(500, {}))
        : Promise.resolve(res(401, { detail: 'expired' })),
    )
    vi.stubGlobal('fetch', fetchMock)

    const expired = vi.fn()
    window.addEventListener('staff-expired', expired)

    const p = api('/admin/orders', { staff: true })
    await expect(drive(p)).rejects.toThrow(ApiError)

    expect(tokens.staff).toBeNull()
    expect(expired).toHaveBeenCalledTimes(1)
  })

  it('401 на /admin/auth/login не вызывает switch', async () => {
    tokens.customer = 'customer-token'
    tokens.staff = 'old-staff-token'

    const fetchMock = vi.fn((url: string) =>
      url === '/api/admin/auth/switch'
        ? Promise.resolve(res(200, { token: 'new-staff-token' }))
        : Promise.resolve(res(401, { detail: 'bad password' })),
    )
    vi.stubGlobal('fetch', fetchMock)

    const p = api('/admin/auth/login', { staff: true })
    await expect(drive(p)).rejects.toThrow(ApiError)

    const switches = fetchMock.mock.calls.filter(([u]) => u === '/api/admin/auth/switch')
    expect(switches).toHaveLength(0)
  })
})
