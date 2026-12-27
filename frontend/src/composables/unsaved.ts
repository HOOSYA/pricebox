// Пользователь что-то вводил на текущей странице (поле, редактор, переключатель) — перезагрузка сейчас
// потеряет ввод. Обновление приложения и «потянуть — обновить» сверяются с этим и ждут ухода со страницы.
import type { Router } from 'vue-router'

const EDITABLE = /^(INPUT|TEXTAREA|SELECT)$/
let typed = false

const editable = (el: Element | null): boolean =>
  !!el && ((el as HTMLElement).isContentEditable || EDITABLE.test(el.tagName))

/** На странице есть несохранённый ввод (что-то печатали после перехода) или прямо сейчас в фокусе поле */
export function hasUnsavedInput(): boolean {
  return typed || editable(document.activeElement)
}

/** Форма сохранена/отправлена — ввод больше не жалко (необязательно: переход на другую страницу сбрасывает сам) */
export function markSaved() { typed = false }

let installed = false
export function installUnsavedTracker(router: Router) {
  if (installed) return
  installed = true
  document.addEventListener('input', (e) => { if (editable(e.target as Element | null)) typed = true }, true)
  router.afterEach(() => { typed = false })
}
