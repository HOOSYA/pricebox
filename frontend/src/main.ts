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

// После обновления старые файлы страниц удаляются — если их не удалось загрузить, перезагружаемся один раз
router.onError((err) => {
  if (/dynamically imported module|Importing a module script failed|Failed to fetch/i.test(String(err?.message))
      && !sessionStorage.getItem('chunk_reload')) {
    sessionStorage.setItem('chunk_reload', '1')
    location.reload()
  }
})
router.afterEach(() => sessionStorage.removeItem('chunk_reload'))

const app = createApp(App).use(createPinia()).use(router)
app.mount('#app')
initNative(router)

waitForTelegram().then(() => {
  initTheme()
  useAuth().init()
  // В Telegram и MAX свайп вниз сворачивает мини-приложение — там своё поведение
  if (!inMessenger()) installPullRefresh()
})
