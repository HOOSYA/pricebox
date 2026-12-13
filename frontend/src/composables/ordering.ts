import { ref } from 'vue'
import { api } from '@/api/client'

export interface OrderingState { open: boolean; message: string; next_open: string | null; schedule: string }

// Открыт ли приём заказов для текущего клиента (общее окно магазина и окно его менеджера)
export function useOrdering() {
  const state = ref<OrderingState | null>(null)
  const load = () => api<OrderingState>('/ordering').then((s) => (state.value = s)).catch(() => { /* офлайн — проверит сервер */ })
  return { state, load }
}

export function nextOpenText(s: OrderingState | null): string {
  if (!s?.next_open) return ''
  const d = new Date(s.next_open)
  const day = d.toLocaleDateString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' })
  return `Приём откроется ${day} в ${d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`
}
