import { computed, ref } from 'vue'
import { api } from '@/api/client'

/** Идёт ли сейчас предзаказ. Пока закрыт — клиент его не видит: ни кнопок, ни раздела. */
export interface PreorderInfo { open: boolean; closes_at?: string | null; round?: string; show_prices?: boolean; items?: number }

const state = ref<PreorderInfo>({ open: false })
let loadedAt = 0
let pending: Promise<void> | null = null

export function loadPreorder(force = false): Promise<void> {
  if (!force && (pending || Date.now() - loadedAt < 60_000)) return pending ?? Promise.resolve()
  pending = api<PreorderInfo>('/preorder')
    .then((s) => { state.value = s; loadedAt = Date.now() })
    .catch(() => { /* офлайн — оставляем что было */ })
    .finally(() => { pending = null })
  return pending
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') loadPreorder() })
}

/** «до чт, 18:00» — когда закрывается текущий круг */
export function closesText(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  const day = d.toLocaleDateString('ru-RU', { weekday: 'short', day: 'numeric', month: 'long' })
  return `до ${day}, ${d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`
}

export function usePreorder() {
  loadPreorder()
  return { preorder: state, open: computed(() => state.value.open), reload: () => loadPreorder(true) }
}
