import { defineStore } from 'pinia'
import type { Product, Quote } from '@/api/types'
import { packPrice } from '@/api/format'
import { api, tokens } from '@/api/client'

/** Позиция корзины: снимок товара на момент добавления; qty — количество упаковок/банчей. */
export interface CartLine {
  id: number
  title: string
  image: string | null
  pack_qty: number | null
  price_unit: Product['price_unit']
  unit_price: number // за единицу заказа (упаковку)
  price_per_stem: number | null
  qty: number
  price_version_id: number | null
  /** Своя позиция предзаказа: клиент описал словами то, чего нет в каталоге (id < 0, цены нет) */
  custom?: boolean
}

const MAX_QTY = 999

/**
 * Корзина живёт на сервере — одна на аккаунт: сайт, Telegram, MAX, любое устройство.
 * На устройстве — копия для мгновенного показа и гостевая корзина до входа.
 * Две корзины: обычный заказ по прайсу (cart) и предзаказ по полному каталогу (pre) — не смешиваются.
 */
function makeCart(id: string, kind: 'order' | 'pre') {
const KEY = kind === 'pre' ? 'precart_v1' : 'cart_v1'
/** Чья корзина в памяти устройства: id аккаунта или 'guest' (собрана до входа) */
const OWNER = kind === 'pre' ? 'precart_owner' : 'cart_owner'
const PATH = kind === 'pre' ? '/cart?kind=pre' : '/cart'
let pushTimer: ReturnType<typeof setTimeout> | null = null
return defineStore(id, {
  state: () => ({ lines: JSON.parse(localStorage.getItem(KEY) || '[]') as CartLine[], synced: false, kind }),
  getters: {
    count: (s) => s.lines.reduce((a, l) => a + l.qty, 0),
    positions: (s) => s.lines.length,
    total: (s) => Math.round(s.lines.reduce((a, l) => a + Math.round(l.unit_price * l.qty * 100), 0)) / 100,
    qtyOf: (s) => (id: number) => s.lines.find((l) => l.id === id)?.qty ?? 0,
    /** Позиции из каталога — их сверяем с сервером; свои позиции проверять не с чем */
    catalogLines: (s) => s.lines.filter((l) => !l.custom),
    customLines: (s) => s.lines.filter((l) => l.custom),
  },
  actions: {
    persist() {
      localStorage.setItem(KEY, JSON.stringify(this.lines))
      if (!tokens.customer) { localStorage.setItem(OWNER, 'guest'); return }
      if (pushTimer) clearTimeout(pushTimer)
      pushTimer = setTimeout(() => this.push(), 500)
    },
    async push() {
      pushTimer = null
      if (!tokens.customer) return
      try { await api(PATH, { method: 'PUT', body: { lines: this.lines } }) } catch { /* сеть — отправим при следующем изменении */ }
    },
    /** После входа: гостевая корзина складывается с сохранённой в аккаунте, иначе берём серверную. */
    async attach(customerId: number) {
      const owner = localStorage.getItem(OWNER)
      // owner === null — корзина, собранная до появления серверной корзины: тоже переносим в аккаунт
      const guest = (owner === 'guest' || owner === null) && this.lines.length > 0
      try {
        const r = guest
          ? await api<{ lines: CartLine[] }>(PATH, { method: 'PUT', body: { lines: this.lines, merge: true } })
          : await api<{ lines: CartLine[] }>(PATH)
        this.lines = r.lines
        this.synced = true
        localStorage.setItem(KEY, JSON.stringify(this.lines))
        localStorage.setItem(OWNER, String(customerId))
      } catch { /* сервер недоступен — работаем с копией на устройстве */ }
    },
    /** Подтянуть изменения с другого устройства (при возврате на вкладку) */
    async pull() {
      if (!tokens.customer || pushTimer) return
      try {
        const r = await api<{ lines: CartLine[] }>(PATH)
        this.lines = r.lines
        localStorage.setItem(KEY, JSON.stringify(this.lines))
      } catch { /* не критично */ }
    },
    /** Выход: корзина остаётся в аккаунте, с устройства убираем */
    detach() {
      if (pushTimer) { clearTimeout(pushTimer); pushTimer = null }
      this.lines = []
      this.synced = false
      localStorage.removeItem(KEY)
      localStorage.removeItem(OWNER)
    },
    set(p: Product, qty: number, versionId: number | null) {
      qty = Math.max(0, Math.min(MAX_QTY, Math.floor(qty) || 0))
      const i = this.lines.findIndex((l) => l.id === p.id)
      if (qty === 0) { if (i >= 0) this.lines.splice(i, 1) }
      else if (i >= 0) this.lines[i].qty = qty
      else this.lines.push({
        id: p.id, title: p.title, image: p.image?.thumb ?? null, pack_qty: p.pack_qty, price_unit: p.price_unit,
        unit_price: packPrice(p) ?? 0, price_per_stem: p.price_per_stem, qty, price_version_id: versionId,
      })
      this.persist()
    },
    /** Своя позиция (только предзаказ). Такое же название — складываем количество. */
    addCustom(title: string, qty: number, unit: 'pack' | 'piece') {
      title = title.replace(/\s+/g, ' ').trim().slice(0, 200)
      qty = Math.max(1, Math.min(MAX_QTY, Math.floor(qty) || 1))
      if (title.length < 2) return
      const same = this.lines.find((l) => l.custom && l.price_unit === unit && l.title.toLowerCase() === title.toLowerCase())
      if (same) same.qty = Math.min(MAX_QTY, same.qty + qty)
      else this.lines.push({ id: -Date.now(), custom: true, title, image: null, pack_qty: null, price_unit: unit,
        unit_price: 0, price_per_stem: null, qty, price_version_id: null })
      this.persist()
    },
    setQty(id: number, qty: number) {
      const l = this.lines.find((x) => x.id === id)
      if (!l) return
      qty = Math.max(0, Math.min(MAX_QTY, Math.floor(qty) || 0))
      if (qty === 0) this.remove(id)
      else { l.qty = qty; this.persist() }
    },
    remove(id: number) { this.lines = this.lines.filter((l) => l.id !== id); this.persist() },
    clear() { this.lines = []; this.persist() },
    /** Сверка со свежим расчётом сервера: обновляет цены, убирает исчезнувшие позиции. Возвращает список изменений. */
    applyQuote(q: Quote) {
      const changes: string[] = []
      const byId = new Map(q.lines.map((l) => [l.product_id, l]))
      const next: CartLine[] = []
      for (const l of this.lines) {
        if (l.custom) { next.push(l); continue }
        const s = byId.get(l.id)
        if (!s) { changes.push(`«${l.title}» больше нет в ${kind === 'pre' ? 'каталоге' : 'прайсе'} — убрано из заказа`); continue }
        if (l.unit_price > 0 && Math.abs(s.unit_price - l.unit_price) >= 0.01) {
          changes.push(`«${s.title}»: цена изменилась ${l.unit_price.toLocaleString('ru-RU')} → ${s.unit_price.toLocaleString('ru-RU')} ₽`)
        }
        next.push({ ...l, title: s.title, image: s.image ?? l.image, pack_qty: s.pack_qty, price_unit: s.price_unit,
          unit_price: s.unit_price, price_per_stem: s.price_per_stem, price_version_id: q.version_id })
      }
      this.lines = next
      this.persist()
      return changes
    },
    /** Добавить позиции (повтор заказа) */
    addLines(lines: Quote['lines'], versionId: number | null) {
      for (const s of lines) {
        const l = this.lines.find((x) => x.id === s.product_id)
        if (l) l.qty = Math.min(MAX_QTY, l.qty + s.qty)
        else this.lines.push({ id: s.product_id, title: s.title, image: s.image, pack_qty: s.pack_qty, price_unit: s.price_unit,
          unit_price: s.unit_price, price_per_stem: s.price_per_stem, qty: s.qty, price_version_id: versionId })
      }
      this.persist()
    },
  },
})
}

export const useCart = makeCart('cart', 'order')
/** Корзина предзаказа: позиции полного каталога, оформляется отдельно */
export const usePreCart = makeCart('precart', 'pre')
export type CartStore = ReturnType<typeof useCart>
