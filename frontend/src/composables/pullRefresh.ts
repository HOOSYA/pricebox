// «Потянуть вниз — обновить», как в приложениях. В приложении на экране «Домой» браузерного обновления нет,
// а на плохой связи страница иногда застревает — свайп вниз от самого верха перезагружает её.
// Не мешает: горизонтальным лентам, прокрутке внутри шторок и чата, полям ввода.

import { hasUnsavedInput } from './unsaved'

const THRESHOLD = 80 // px протяжки (с учётом сопротивления), после которых отпускание обновляет страницу

function scrolledInside(el: Element | null): boolean {
  for (let n = el; n && n !== document.body; n = n.parentElement) {
    const s = getComputedStyle(n)
    if (/(auto|scroll)/.test(s.overflowY) && n.scrollHeight > n.clientHeight + 1 && n.scrollTop > 0) return true
  }
  return false
}

export function installPullRefresh() {
  if (!matchMedia('(pointer: coarse)').matches) return
  const root = document.documentElement
  const ind = document.createElement('div')
  ind.setAttribute('aria-hidden', 'true')
  ind.style.cssText = 'position:fixed;left:50%;top:calc(var(--safe-top) + 6px);z-index:70;width:40px;height:40px;margin-left:-20px;'
    + 'border-radius:50%;display:grid;place-items:center;pointer-events:none;opacity:0;transform:translateY(-60px);'
    + 'background:rgb(var(--cream));box-shadow:0 6px 20px rgba(42,20,24,.18);color:rgb(var(--wine-700));transition:opacity .15s'
  ind.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
    + '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>'
  document.body.appendChild(ind)
  const svg = ind.firstElementChild as SVGElement

  let y0: number | null = null
  let x0 = 0
  let pull = 0
  let busy = false

  const reset = () => {
    y0 = null; pull = 0
    ind.style.transition = 'opacity .15s, transform .2s'
    ind.style.opacity = '0'; ind.style.transform = 'translateY(-60px)'
  }
  const blocked = (t: EventTarget | null) => {
    if (busy || window.scrollY > 0) return true
    if (root.classList.contains('sheet-open') || root.classList.contains('chat-full') || root.classList.contains('kb-open')) return true
    const el = t as Element | null
    if (!el || el.closest('input,textarea,select,[contenteditable],[data-no-pull]')) return true
    return scrolledInside(el)
  }

  document.addEventListener('touchstart', (e) => {
    if (e.touches.length !== 1 || blocked(e.target)) { y0 = null; return }
    y0 = e.touches[0].clientY; x0 = e.touches[0].clientX; pull = 0
    ind.style.transition = 'none'
  }, { passive: true })

  document.addEventListener('touchmove', (e) => {
    if (y0 === null) return
    const dy = e.touches[0].clientY - y0
    const dx = Math.abs(e.touches[0].clientX - x0)
    if (dy <= 0 || window.scrollY > 0 || (pull === 0 && dx > dy)) { if (pull) reset(); else y0 = null; return }
    pull = Math.min(130, dy * 0.5) // сопротивление: палец проходит вдвое больше
    const k = Math.min(1, pull / THRESHOLD)
    ind.style.opacity = String(Math.min(1, k * 1.4))
    ind.style.transform = `translateY(${pull - 40}px)`
    svg.style.transform = `rotate(${k * 270}deg)`
    ind.style.color = k >= 1 ? 'rgb(var(--wine-700))' : 'rgb(var(--ink-soft))'
  }, { passive: true })

  const end = () => {
    if (y0 === null) return
    // Случайная протяжка на заполненной форме (комментарий к заказу, карточка товара) стирала ввод — спрашиваем
    if (pull >= THRESHOLD && hasUnsavedInput() && !confirm('Обновить страницу? Введённое на ней пропадёт.')) { reset(); return }
    if (pull >= THRESHOLD) {
      busy = true
      ind.style.transition = 'transform .2s'
      ind.style.transform = 'translateY(24px)'
      svg.style.transition = 'transform .8s linear'
      let a = 270
      const spin = setInterval(() => { a += 360; svg.style.transform = `rotate(${a}deg)` }, 800)
      svg.style.transform = `rotate(${(a += 360)}deg)`
      void spin
      setTimeout(() => location.reload(), 150)
      return
    }
    reset()
  }
  document.addEventListener('touchend', end, { passive: true })
  document.addEventListener('touchcancel', reset, { passive: true })
}
