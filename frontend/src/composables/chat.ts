import { ref } from 'vue'
import { api, tokens } from '@/api/client'

/** Непрочитанные ответы магазина в чате клиента — для значка в меню */
export const chatUnread = ref(0)
let last = 0
export async function refreshChatUnread(force = false) {
  if (!tokens.customer) { chatUnread.value = 0; return }
  if (!force && Date.now() - last < 20_000) return
  last = Date.now()
  try { chatUnread.value = (await api<{ unread: number }>('/me/chat/unread')).unread } catch { /* офлайн */ }
}
