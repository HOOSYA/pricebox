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
import { registerSW } from 'virtual:pwa-register'

// Обновление приложения: новый service worker активируется сразу и страница перезагружается.
// Проверяем раз в минуту и при возврате в приложение (Telegram держит Mini App открытым часами).
const updateSW = registerSW({
  immediate: true,
  onRegisteredSW(_url, reg) {
    if (!reg) return
    const check = () => { if (navigator.onLine) reg.update().catch(() => {}) }
    setInterval(check, 60_000)
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') check() })
  },
})
void updateSW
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

waitForTelegram().then(() => {
  initTheme()
  useAuth().init()
  // В Telegram и MAX свайп вниз сворачивает мини-приложение — там своё поведение
  if (!inMessenger()) installPullRefresh()
})
