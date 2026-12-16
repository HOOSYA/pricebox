/** Персональная скидка клиента: сумма со скидкой — так же, как считает сервер (округление до копеек). */
export function discountOf(pct: number | null | undefined, subtotal: number): { pct: number; amount: number; total: number } {
  const p = Math.max(0, Number(pct) || 0)
  const total = Math.round(subtotal * (100 - p)) / 100
  return { pct: p, amount: Math.round((subtotal - total) * 100) / 100, total }
}
