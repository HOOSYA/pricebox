// Запасные варианты для старых WebView (Android System WebView без обновлений, старые iOS)
/** AbortSignal.timeout есть не везде (Chrome < 103, Safari < 16) — иначе обычный таймер */
export function timeoutSignal(ms: number): AbortSignal {
  if (typeof AbortSignal.timeout === 'function') return AbortSignal.timeout(ms)
  const c = new AbortController()
  setTimeout(() => c.abort(), ms)
  return c.signal
}
