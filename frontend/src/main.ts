import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router } from './router'
import { initTheme } from './composables/theme'
import { installKeyboard } from './composables/keyboard'
import { inMessenger, waitForTelegram } from './composables/telegram'
import { installPullRefresh } from './composables/pullRefresh'
import { initNative } from './composables/native'
import { useAuth } from './stores/auth'
import { isChunkError, reloadOnce } from './router/lazy'
import { noteNet } from './composables/network'
import './styles/main.css'
import { installAppUpdate } from './composables/appUpdate'
import { hasUnsavedInput, installUnsavedTracker } from './composables/unsaved'
import { tokens } from './api/client'

// Обновление приложения: новый service worker включается сразу, а страница перезагружается,
// только когда это не потеряет ввод (см. composables/appUpdate)
installUnsavedTracker(router)
installAppUpdate(router)
installKeyboard()

// После выкладки старые файлы страниц удаляются: открытая страница (или старый index.html) просит файл,
// которого уже нет, — перезагружаемся один раз (не чаще раза в 30 с, чтобы не зациклиться)
router.onError((err) => {
  if (!isChunkError(err)) return
  if (reloadOnce()) return
  noteNet(false)  // уже открытое приложение остаётся на текущей странице, плашка «Нет связи» подскажет причину
  window.__bootFail?.('Не удалось загрузить страницу. Проверьте интернет и перезагрузите.')
})
// Vite не смог подгрузить зависимость страницы (js/css) — та же причина
window.addEventListener('vite:preloadError', () => { reloadOnce() })

const app = createApp(App).use(createPinia()).use(router)
let started = false, broken = false
// Ошибки в компонентах — в консоль; если сломался сам запуск — запасной экран «Перезагрузить» вместо белого
app.config.errorHandler = (err, _inst, info) => {
  console.error('[app]', info, err)
  if (!started) { broken = true; window.__bootFail?.() }
}
try {
  app.mount('#app')
  started = true
} catch (e) {
  broken = true
  console.error('[app] mount', e)
  window.__bootFail?.()
}
// Первая страница загрузилась и что-то нарисовано — убираем заставку, если она успела появиться поверх
router.isReady().then(() => {
  if (!broken && document.getElementById('app')?.childElementCount) window.__bootReady?.()
}, () => {})
initNative(router)

// Сессия управления истекла, и войти заново через аккаунт сайта не вышло — на страницу входа (с возвратом сюда).
// Если на странице несохранённый ввод — не уводим: следующий переход по разделам управления сам попросит войти.
window.addEventListener('staff-expired', () => {
  const r = router.currentRoute.value
  if (r.path.startsWith('/admin') && r.path !== '/admin/login' && !hasUnsavedInput() && !tokens.staff)
    router.replace({ path: '/admin/login', query: { next: r.fullPath } })
})

waitForTelegram().then(() => {
  initTheme()
  useAuth().init()
  // В Telegram и MAX свайп вниз сворачивает мини-приложение — там своё поведение
  if (!inMessenger()) installPullRefresh()
})
