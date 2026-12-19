// Экранная клавиатура на телефоне: пока поле ввода в фокусе — у <html> класс kb-open (прячем нижнее меню,
// липкие панели), а --vvh / --vvt — высота и сдвиг видимой области (над клавиатурой). Так чат и поиск
// держат поле ввода прямо над клавиатурой и в Safari, и в Android, и в Telegram/MAX.
import { ref } from 'vue'

export const kbOpen = ref(false)
const IOS = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

/** Экран чата открыт: страница под ним не прокручивается. Иначе iPhone при открытии клавиатуры прокручивает
 *  саму страницу, и окно чата вместе с полем ввода уезжает за клавиатуру. Счётчик — чатов может быть несколько. */
let locks = 0
export function lockScroll(on: boolean) {
  locks = Math.max(0, locks + (on ? 1 : -1))
  document.documentElement.classList.toggle('scroll-lock', locks > 0)
}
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
  // Переменные на <html> пересчитывают стили всей страницы — пишем только изменившиеся
  const last: Record<string, string> = {}
  const setVar = (k: string, v: string) => { if (last[k] !== v) { last[k] = v; root.style.setProperty(k, v) } }
  const sync = () => {
    // iPhone с открытым чатом: Safari всё равно прокручивает страницу к полю ввода — возвращаем её наверх,
    // а окно чата само встаёт над клавиатурой по --vvt/--vvh
    if (IOS && locks > 0 && window.scrollY !== 0) window.scrollTo(0, 0)
    const h = vv ? vv.height : window.innerHeight
    setVar('--vvh', `${Math.round(h)}px`)
    setVar('--vvt', `${Math.round(vv ? vv.offsetTop : 0)}px`)
    // Сколько снизу закрыто клавиатурой (iOS не сжимает страницу — шторки поднимаем на эту высоту)
    setVar('--kb', `${Math.max(0, Math.round(window.innerHeight - h - (vv ? vv.offsetTop : 0)))}px`)
    // iPhone: после клавиатуры «раскладка» (layout viewport) часто остаётся сдвинутой или укороченной, и всё,
    // что fixed bottom-0, висит над краем экрана, пока не прокрутишь. Считаем разрыв между низом видимой области
    // и низом раскладки и сдвигаем нижние панели на него (класс .stick-bottom). Без зума и без клавиатуры.
    let gap = 0
    if (vv && !kbOpen.value && Math.abs(vv.scale - 1) < 0.01) {
      gap = Math.round(vv.offsetTop + vv.height - window.innerHeight)
      if (Math.abs(gap) < 2 || Math.abs(gap) > 500) gap = 0
    }
    setVar('--vv-gap', `${gap}px`)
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
      sync()
      if (was && !kbOpen.value) {
        // Подталкиваем Safari пересчитать раскладку (прокрутка на 1px туда-обратно), и сверяемся ещё раз,
        // когда анимация клавиатуры точно закончилась.
        const nudge = () => {
          if ((vv?.offsetTop ?? 0) > 0 || Math.abs((vv?.height ?? window.innerHeight) - window.innerHeight) > 1) {
            const y = window.scrollY
            window.scrollTo(window.scrollX, y + 1)
            window.scrollTo(window.scrollX, y)
          }
          sync()
        }
        setTimeout(nudge, 120)
        setTimeout(nudge, 450)
        setTimeout(sync, 900)
      }
    }, 60)
  }
  document.addEventListener('focusin', update)
  document.addEventListener('focusout', update)
}
