// Экранная клавиатура на телефоне: пока поле ввода в фокусе — у <html> класс kb-open (прячем нижнее меню,
// липкие панели), а --vvh / --vvt — высота и сдвиг видимой области (над клавиатурой). Так чат и поиск
// держат поле ввода прямо над клавиатурой и в Safari, и в Android, и в Telegram/MAX.
import { ref } from 'vue'

export const kbOpen = ref(false)
const TEXT = /^(text|search|email|tel|url|password|number)$/

function isTyping(el: Element | null): boolean {
  if (!el) return false
  if (el instanceof HTMLTextAreaElement) return !el.readOnly
  if (el instanceof HTMLInputElement) return TEXT.test(el.type) && !el.readOnly
  return (el as HTMLElement).isContentEditable
}

export function installKeyboard() {
  const touch = matchMedia('(pointer: coarse)').matches
  const root = document.documentElement
  const vv = window.visualViewport
  const sync = () => {
    const h = vv ? vv.height : window.innerHeight
    root.style.setProperty('--vvh', `${Math.round(h)}px`)
    root.style.setProperty('--vvt', `${Math.round(vv ? vv.offsetTop : 0)}px`)
    // Сколько снизу закрыто клавиатурой (iOS не сжимает страницу — шторки поднимаем на эту высоту)
    root.style.setProperty('--kb', `${Math.max(0, Math.round(window.innerHeight - h - (vv ? vv.offsetTop : 0)))}px`)
  }
  sync()
  vv?.addEventListener('resize', sync)
  vv?.addEventListener('scroll', sync)
  window.addEventListener('resize', sync)
  if (!touch) return
  let t: number | undefined
  const update = () => {
    clearTimeout(t)
    // focusout → focusin при переходе между полями: не моргаем меню
    t = window.setTimeout(() => {
      const was = kbOpen.value
      kbOpen.value = isTyping(document.activeElement)
      root.classList.toggle('kb-open', kbOpen.value)
      // iPhone: после закрытия клавиатуры видимая область остаётся сдвинутой, и нижнее меню «отклеивается»
      // и ездит по странице до следующей прокрутки. Возвращаем страницу на место.
      if (was && !kbOpen.value) setTimeout(() => { if ((vv?.offsetTop ?? 0) > 0 || window.scrollY < 0) window.scrollTo(window.scrollX, window.scrollY) ; sync() }, 250)
    }, 60)
  }
  document.addEventListener('focusin', update)
  document.addEventListener('focusout', update)
}
