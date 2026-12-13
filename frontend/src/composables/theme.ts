import { ref, watch } from 'vue'
import { setupMiniApp, tg } from './telegram'
import { pageBg } from './brand'

type Mode = 'light' | 'dark' | 'system'
const mode = ref<Mode>((localStorage.getItem('theme') as Mode) || 'system')
const isDark = ref(document.documentElement.classList.contains('dark'))
const mq = matchMedia('(prefers-color-scheme: dark)')

function apply() {
  const t = tg()
  const dark = mode.value === 'system' ? (t ? t.colorScheme === 'dark' : mq.matches) : mode.value === 'dark'
  isDark.value = dark
  document.documentElement.classList.toggle('dark', dark)
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => m.setAttribute('content', pageBg(dark)))
  setupMiniApp(dark)
}

watch(mode, (m) => {
  m === 'system' ? localStorage.removeItem('theme') : localStorage.setItem('theme', m)
  apply()
})
mq.addEventListener('change', apply)

export function initTheme() {
  apply()
  tg()?.onEvent('themeChanged', apply)
}

export function useTheme() {
  return { mode, isDark, toggle: () => (mode.value = isDark.value ? 'light' : 'dark') }
}
