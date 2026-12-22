// Черновик сообщения: набранный текст переживает обрыв связи, перезагрузку и обновление приложения.
// Хранится на устройстве до успешной отправки.
import { watch, type Ref } from 'vue'
import { isOffline, newKey } from '@/api/client'

const read = (k: string) => { try { return localStorage.getItem(k) ?? '' } catch { return '' } }
const write = (k: string, v: string) => {
  try { v.trim() ? localStorage.setItem(k, v.slice(0, 4000)) : localStorage.removeItem(k) } catch { /* хранилище недоступно */ }
}

export function useDraft(key: () => string, text: Ref<string>) {
  watch(key, (k) => { text.value = read('draft:' + k) }, { immediate: true })
  watch(text, (v) => write('draft:' + key(), v))
}

/** Ключ повтора отправки: тот же, пока текст и фото не менялись, — повторное нажатие после обрыва не задвоит сообщение */
export function useSendKey(content: () => unknown) {
  let key = ''
  watch(content, () => { key = '' }, { deep: true })
  return { get: () => (key ||= newKey()), done: () => { key = '' } }
}

/** Понятная ошибка отправки: при обрыве — что текст на месте и можно повторить */
export const sendError = (e: unknown) => isOffline(e)
  ? 'Не отправлено — нет связи. Текст сохранён, нажмите «Отправить» ещё раз.'
  : (e as Error).message || 'Не удалось отправить'
