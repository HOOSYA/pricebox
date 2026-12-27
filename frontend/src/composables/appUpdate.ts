// Обновление приложения (service worker). Новый воркер включается сразу (skipWaiting + clientsClaim), а вот
// перезагрузка страницы — только когда она ничего не теряет: раньше (registerType: 'autoUpdate') страница
// перезагружалась посреди заполнения формы в управлении или комментария к заказу, и ввод пропадал.
// Есть несохранённый ввод — ждём: следующий переход по приложению станет обычной загрузкой страницы
// (уже новой версии), либо перезагрузимся, когда вернутся в приложение, а ввода не будет.
import type { Router } from 'vue-router'
import { hasUnsavedInput } from './unsaved'

let pending = false

export function installAppUpdate(router: Router) {
  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return
  const sw = navigator.serviceWorker
  // Первая установка воркера (на странице ещё не было управляющего) — это не обновление, перезагружать незачем
  let hadController = !!sw.controller

  const apply = () => {
    if (hasUnsavedInput()) { pending = true; return }
    pending = false
    location.reload()
  }
  sw.addEventListener('controllerchange', () => {
    if (!hadController) { hadController = true; return }
    apply()
  })
  // Переход внутри приложения при ожидающем обновлении — полной загрузкой нужной страницы
  router.beforeEach((to, from) => {
    if (!pending || !from.matched.length) return true
    pending = false
    location.assign(router.resolve(to).href)
    return false
  })
  document.addEventListener('visibilitychange', () => {
    if (pending && document.visibilityState === 'visible' && !hasUnsavedInput()) apply()
  })

  // Проверяем обновление раз в минуту и при возврате в приложение (Telegram держит Mini App открытым часами)
  sw.register('/sw.js', { scope: '/' }).then((reg) => {
    const check = () => { if (navigator.onLine) reg.update().catch(() => {}) }
    setInterval(check, 60_000)
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') check() })
  }).catch(() => { /* нет поддержки / приватный режим — работаем без офлайн-кэша */ })
}
