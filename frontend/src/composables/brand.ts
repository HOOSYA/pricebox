import type { Brand } from '@/api/types'

// Фирменный цвет → гамма 50…950 (700 — сам цвет). Стандартный цвет даёт исходную вручную подобранную гамму.
const STEPS: [number, number][] = [[50, .94], [100, .88], [200, .74], [300, .55], [400, .34], [500, .17], [600, .07], [700, 0],
  [800, -.18], [900, -.46], [950, -.66]]
const DEFAULT = '#7a1230'
// Нейтральные цвета с лёгким оттенком фирменного: [переменная, серый (r,g,b), доля фирменного]
const NEUTRAL: [string, number[], number][] = [['cream', [250, 250, 249], .02], ['ink', [24, 24, 27], .12], ['ink-soft', [100, 100, 108], .18],
  ['night', [12, 12, 14], .08], ['night-card', [22, 22, 26], .08], ['night-line', [44, 44, 50], .12]]

function rgb(hex: string) { const n = parseInt(hex.slice(1), 16); return [n >> 16, (n >> 8) & 255, n & 255] }
function mix(c: number[], t: number) { const to = t > 0 ? 255 : 0; const k = Math.abs(t); return c.map((x) => Math.round(x + (to - x) * k)) }

/** Цвет фона страницы (для полосы браузера и шапки Telegram) */
export function pageBg(dark: boolean) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(dark ? '--night' : '--cream').trim().split(/\s+/).map(Number)
  return v.length === 3 ? '#' + v.map((x) => x.toString(16).padStart(2, '0')).join('') : (dark ? '#140B0E' : '#FBF7F5')
}

export function applyBrand(b: Brand) {
  const root = document.documentElement.style
  const hex = (b.accent || DEFAULT).toLowerCase()
  for (const [k] of STEPS) root.removeProperty(`--wine-${k}`)
  for (const [k] of NEUTRAL) root.removeProperty(`--${k}`)
  if (hex !== DEFAULT && /^#[0-9a-f]{6}$/.test(hex)) {
    const c = rgb(hex)
    for (const [k, t] of STEPS) root.setProperty(`--wine-${k}`, mix(c, t).join(' '))
    for (const [k, g, a] of NEUTRAL) root.setProperty(`--${k}`, g.map((x, i) => Math.round(x * (1 - a) + c[i] * a)).join(' '))
  }
  const dark = document.documentElement.classList.contains('dark')
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => m.setAttribute('content', pageBg(dark)))
  if (!document.title.includes('—') || document.title.startsWith('Актуальный')) document.title = `${b.title} — ${b.short}`
  const icon = document.querySelector<HTMLLinkElement>('link[rel=icon]')
  if (icon && b.logo) { icon.href = b.logo; icon.type = b.logo.endsWith('.svg') ? 'image/svg+xml' : 'image/png' }
}
