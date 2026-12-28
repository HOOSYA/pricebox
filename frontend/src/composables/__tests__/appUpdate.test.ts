import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

type AppUpdate = typeof import('@/composables/appUpdate')

let appUpdate: AppUpdate
let router: ReturnType<typeof createRouter>

let reload: ReturnType<typeof vi.fn>
let assign: ReturnType<typeof vi.fn>

type Listener = (ev?: unknown) => void
let swListeners: Record<string, Listener[]>
let sw: {
  controller: unknown
  addEventListener: ReturnType<typeof vi.fn>
  register: ReturnType<typeof vi.fn>
}

const Empty = { template: '<div />' }

beforeEach(async () => {
  vi.resetModules()
  appUpdate = await import('@/composables/appUpdate')

  vi.stubEnv('PROD', true)

  reload = vi.fn()
  assign = vi.fn()
  vi.stubGlobal('location', { reload, assign })

  swListeners = {}
  sw = {
    controller: undefined,
    addEventListener: vi.fn((type: string, cb: Listener) => {
      ;(swListeners[type] ??= []).push(cb)
    }),
    // Периодическая проверка обновлений не нужна в тесте — пусть регистрация «не поддерживается»
    register: vi.fn(() => Promise.reject(new Error('no support'))),
  }
  Object.defineProperty(navigator, 'serviceWorker', { value: sw, configurable: true })

  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: Empty },
      { path: '/next', component: Empty },
    ],
  })
  await router.push('/')
  await router.isReady()

  const active = document.activeElement
  if (active instanceof HTMLElement) active.blur()
})

function fireControllerChange() {
  for (const cb of swListeners['controllerchange'] ?? []) cb()
}

describe('appUpdate', () => {
  it('controllerchange без несохранённого ввода — перезагрузка', () => {
    sw.controller = {}
    appUpdate.installAppUpdate(router)

    fireControllerChange()

    expect(reload).toHaveBeenCalledTimes(1)
    expect(assign).not.toHaveBeenCalled()
  })

  it('controllerchange с вводом — без перезагрузки; следующий переход делает assign', async () => {
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()

    sw.controller = {}
    appUpdate.installAppUpdate(router)

    fireControllerChange()

    expect(reload).not.toHaveBeenCalled()
    expect(assign).not.toHaveBeenCalled()

    input.blur()
    await router.push('/next')

    expect(reload).not.toHaveBeenCalled()
    expect(assign).toHaveBeenCalledTimes(1)
    expect(assign).toHaveBeenCalledWith('/next')
  })

  it('первая установка воркера (не было controller) — без перезагрузки', () => {
    sw.controller = null
    appUpdate.installAppUpdate(router)

    fireControllerChange()

    expect(reload).not.toHaveBeenCalled()
    expect(assign).not.toHaveBeenCalled()
  })
})
