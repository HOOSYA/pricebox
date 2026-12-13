/** Доступ к ценам и заказу (одобрение регистраций). Сервер всё равно проверяет сам — здесь только интерфейс. */
import { computed } from 'vue'
import { useAuth } from '@/stores/auth'
import { useInfo } from '@/stores/info'

export type AccessState = 'open' | 'guest' | 'pending' | 'rejected'

export function useAccess() {
  const auth = useAuth()
  const info = useInfo()
  const state = computed<AccessState>(() => {
    if (!info.info?.access?.approval) return 'open'
    const c = auth.customer
    if (!c) return 'guest'
    if (c.staff_role || c.access === 'approved' || !c.access) return 'open'
    return c.access === 'rejected' ? 'rejected' : 'pending'
  })
  return { state, open: computed(() => state.value === 'open') }
}
