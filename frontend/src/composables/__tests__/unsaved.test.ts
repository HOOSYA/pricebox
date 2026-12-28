import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

type Unsaved = typeof import('@/composables/unsaved')

let unsaved: Unsaved
let router: ReturnType<typeof createRouter>

const Empty = { template: '<div />' }

beforeEach(async () => {
  vi.resetModules()
  unsaved = await import('@/composables/unsaved')
  const active = document.activeElement
  if (active instanceof HTMLElement) active.blur()
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: Empty },
      { path: '/next', component: Empty },
    ],
  })
  await router.push('/')
  await router.isReady()
  unsaved.installUnsavedTracker(router)
})

function inputEl() {
  const input = document.createElement('input')
  document.body.appendChild(input)
  return input
}

describe('unsaved', () => {
  it('ввод в input ставит флаг несохранённого ввода', () => {
    const input = inputEl()
    input.dispatchEvent(new Event('input', { bubbles: true }))
    expect(unsaved.hasUnsavedInput()).toBe(true)
  })

  it('переход роутера сбрасывает флаг', async () => {
    const input = inputEl()
    input.dispatchEvent(new Event('input', { bubbles: true }))
    expect(unsaved.hasUnsavedInput()).toBe(true)

    await router.push('/next')
    expect(unsaved.hasUnsavedInput()).toBe(false)
  })

  it('фокус в поле считается несохранённым вводом', () => {
    const input = inputEl()
    input.focus()
    expect(unsaved.hasUnsavedInput()).toBe(true)
  })

  it('markSaved сбрасывает флаг', () => {
    const input = inputEl()
    input.dispatchEvent(new Event('input', { bubbles: true }))
    expect(unsaved.hasUnsavedInput()).toBe(true)

    unsaved.markSaved()
    expect(unsaved.hasUnsavedInput()).toBe(false)
  })
})
