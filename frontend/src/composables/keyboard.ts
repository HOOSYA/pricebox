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
  let nativeKb = 0
  let vis = { top: 0, bottom: window.innerHeight }
  const setVar = (k: string, v: string) => { if (last[k] !== v) { last[k] = v; root.style.setProperty(k, v) } }
  const sync = () => {
    // iPhone с открытым чатом: Safari всё равно прокручивает страницу к полю ввода — возвращаем её наверх,
    // а окно чата само встаёт над клавиатурой по --vvt/--vvh
    if (IOS && locks > 0 && window.scrollY !== 0) window.scrollTo(0, 0)
    let h = vv ? vv.height : window.innerHeight
    let top = vv ? vv.offsetTop : 0
    // Приложение на iPhone: клавиатура ложится поверх окна, а видимая область для страницы не меняется
    // (в замерах — полная высота при открытой клавиатуре). Высоту клавиатуры сообщает само приложение
    // (событие keyboardWillShow) — вычитаем её, если окно действительно не уменьшилось.
    if (nativeKb > 0 && kbOpen.value && h + nativeKb > screen.height - 40 && window.innerHeight + nativeKb > screen.height - 40) {
      h = window.innerHeight - nativeKb
      top = 0
    }
    vis = { top, bottom: top + h }
    setVar('--vvh', `${Math.round(h)}px`)
    setVar('--vvt', `${Math.round(top)}px`)
    // Сколько снизу закрыто клавиатурой (iOS не сжимает страницу — шторки поднимаем на эту высоту)
    setVar('--kb', `${Math.max(0, Math.round(window.innerHeight - h - top))}px`)
    // iPhone: после клавиатуры «раскладка» (layout viewport) часто остаётся сдвинутой или укороченной, и всё,
    // что fixed bottom-0, висит над краем экрана, пока не прокрутишь. Считаем разрыв между низом видимой области
    // и низом раскладки и сдвигаем нижние панели на него (класс .stick-bottom). Без зума и без клавиатуры.
    let gap = 0
    if (vv && !kbOpen.value && Math.abs(vv.scale - 1) < 0.01) {
      gap = Math.round(vv.offsetTop + vv.height - window.innerHeight)
      if (Math.abs(gap) < 2 || Math.abs(gap) > 500) gap = 0
    }
    setVar('--vv-gap', `${gap}px`)
    fit()
    if (debug) showDebug()
  }
  // Самопроверка: пока печатаем в окне чата, смотрим, где фактически низ поля ввода. Если он ниже видимой
  // области (iPhone по-разному считает размеры в Safari, на экране «Домой» и в разных версиях iOS) —
  // укорачиваем окно чата ровно на разницу (--kb-fix). Поправка копится: каждое измерение уже с ней.
  let fix = 0
  const fit = () => {
    const el = document.activeElement as HTMLElement | null
    const box = kbOpen.value && el && isTyping(el) ? el.closest<HTMLElement>('.vv-fit, .chat-screen') : null
    let next = 0
    if (box && vv && Math.abs(vv.scale - 1) < 0.01) {
      const target = el!.closest('form') ?? el!
      const bottom = target.getBoundingClientRect().bottom
      const visible = vis.bottom
      next = Math.round(fix + bottom - visible)
      if (next < 2 || next > 600) next = 0
    }
    if (next !== fix) { fix = next; setVar('--kb-fix', `${fix}px`) }
  }
  // Замеры при открытой клавиатуре в чате уходят на сервер (только размеры, без текста) — по ним видно, что
  // именно считает конкретный телефон. Не больше 6 за загрузку страницы.
  let reports = 0
  const report = () => {
    const el = document.activeElement as HTMLElement | null
    const c = kbOpen.value && el ? el.closest<HTMLElement>('.vv-fit, .chat-screen') : null
    if (!c || reports >= 6) return
    reports++
    const f = (el!.closest('form') ?? el!).getBoundingClientRect()
    const b = c.getBoundingClientRect()
    const cs = getComputedStyle(c)
    const r = Math.round
    const body = {
      v: 1, path: location.pathname.replace(/\d+/g, 'N'), ios: IOS, pwa: matchMedia('(display-mode: standalone)').matches,
      os: navigator.userAgent.match(/OS [\d_]+|Android [\d.]+/)?.[0] ?? '', app: /FlowerdashApp|Telegram|MAX/i.exec(navigator.userAgent)?.[0] ?? '',
      iw: window.innerWidth, ih: window.innerHeight, ch: document.documentElement.clientHeight, sh: screen.height,
      sy: r(window.scrollY), vvh: r(vv?.height ?? -1), vvt: r(vv?.offsetTop ?? -1), vvs: vv?.scale ?? -1, pgt: r(vv?.pageTop ?? -1),
      bt: r(b.top), bb: r(b.bottom), ft: r(f.top), fb: r(f.bottom), fix, nkb: nativeKb, ctop: cs.top, chgt: cs.height, pos: cs.position, lock: locks,
    }
    fetch('/api/diag/kb', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive: true }).catch(() => {})
  }
  // ?kbdebug=1 — цифры размеров поверх экрана (чтобы прислать скриншот), ?kbdebug=0 — выключить
  const q = new URLSearchParams(location.search).get('kbdebug')
  if (q !== null) localStorage.setItem('kbdebug', q)
  const debug = localStorage.getItem('kbdebug') === '1'
  let box: HTMLElement | null = null
  const showDebug = () => {
    if (!box) {
      box = document.createElement('div')
      box.style.cssText = 'position:fixed;left:4px;top:40%;z-index:99999;background:rgba(0,0,0,.75);color:#fff;font:11px/1.35 monospace;padding:6px 8px;border-radius:8px;pointer-events:none;white-space:pre'
      document.body.appendChild(box)
    }
    const el = document.activeElement as HTMLElement | null
    const f = el?.closest('form')?.getBoundingClientRect()
    const c = el?.closest('.vv-fit, .chat-screen')?.getBoundingClientRect()
    const r = (n?: number) => (n === undefined ? '-' : Math.round(n))
    box.textContent = [
      `inner ${window.innerWidth}x${window.innerHeight} scrollY ${r(window.scrollY)}`,
      `vv h ${r(vv?.height)} top ${r(vv?.offsetTop)} scale ${vv?.scale.toFixed(2)}`,
      `kb ${kbOpen.value} fix ${fix} nkb ${nativeKb} lock ${locks}`,
      `box ${r(c?.top)}..${r(c?.bottom)}`,
      `form ${r(f?.top)}..${r(f?.bottom)}`,
      `ua ${navigator.userAgent.match(/OS [\d_]+|Android [\d.]+/)?.[0] ?? ''} ${matchMedia('(display-mode: standalone)').matches ? 'pwa' : ''}`,
    ].join('\n')
  }
  // Высота клавиатуры от приложения (Capacitor Keyboard): window-события keyboardWillShow/DidShow/WillHide
  const onKb = (e: Event) => {
    const k = Number((e as Event & { keyboardHeight?: number }).keyboardHeight) || 0
    nativeKb = e.type.includes('Hide') ? 0 : k
    sync()
    setTimeout(sync, 120); setTimeout(sync, 400)
  }
  for (const n of ['keyboardWillShow', 'keyboardDidShow', 'keyboardWillHide', 'keyboardDidHide']) window.addEventListener(n, onKb)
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
      // Клавиатура выезжает с анимацией — перепроверяем положение поля, когда она встала
      if (kbOpen.value) { setTimeout(sync, 150); setTimeout(sync, 400); setTimeout(sync, 800); setTimeout(report, 1000) }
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
