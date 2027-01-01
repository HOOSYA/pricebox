import type { Order, OrderStatus } from './types'
import { isNativeApp, nativeSaveFile } from '@/composables/native'
import { api, tokens } from './client'

/** Запрос от имени сотрудника */
export const adminApi = <T>(path: string, opts: Parameters<typeof api>[1] = {}) => api<T>(path, { ...opts, staff: true })

export interface PriceStats {
  total?: number; auto?: number; confirmed?: number; new?: number; skip?: number; pending?: number
  updated?: number; price_changed?: number; pack_changed?: number; hidden?: number; errors?: number
  unchanged?: number; published_items?: number
  structures?: { sheet: string; header_row: number | null; headers: string[]; column_map: Record<string, number>; preview: unknown[][] }[]
}

export interface PriceVersion {
  id: number; status: 'parsing' | 'mapping' | 'review' | 'published' | 'archived' | 'failed' | 'discarded'
  file_name: string; uploaded_at: string; published_at: string | null; price_date: string | null
  stats: PriceStats; error: string | null; is_current: boolean; uploaded_by?: string | null
}

export interface ProductBrief {
  id: number; title: string; variety: string | null; stem_length_cm: number | null; pack_qty: number | null
  is_active: boolean; aliases: string[]; image: string | null; image_placeholder: boolean
}

export interface PriceRowT {
  id: number; row: number; sheet: string; code: string | null; name: string; group: string | null
  parsed: { title: string; kind: string | null; variety: string | null; stem_length_cm: number | null; pack_qty: number | null
    price_per_stem: number | null; price_per_pack: number | null; color: string | null; country: string | null; price_unit: string }
  decision: 'auto' | 'confirmed' | 'new' | 'skip' | 'pending'; confidence: number
  reasons: Record<string, unknown>; remember: boolean; errors: string[]
  product: ProductBrief | null
  current_price: { price_per_stem: number | null; price_per_pack: number | null; pack_qty: number | null } | null
  alternatives: { product: ProductBrief; score: number }[]
}

export const STATUS_LABEL: Record<PriceVersion['status'], string> = {
  parsing: 'Обработка…', mapping: 'Нужна настройка колонок', review: 'Ожидает проверки', published: 'Опубликован',
  archived: 'В архиве', failed: 'Ошибка', discarded: 'Отменён',
}
export const DECISION_LABEL: Record<PriceRowT['decision'], string> = {
  auto: 'Авто', confirmed: 'Подтверждено', new: 'Новая карточка', skip: 'Пропуск', pending: 'На проверку',
}

export interface AdminOrder extends Order {
  manager?: string | null; manager_id?: number | null
  /** Заказ ИП: организация, адрес, человек на адресе, ветка чата в общем чате или отдельно */
  org?: { id: number; name: string; owner_id: number; point: { id: number; title: string; address: string } | null
    person: { id: number; name: string; phone: string | null } | null; chat_in_common: boolean } | null
  max?: { id: string; username: string | null } | null
  customer?: { id: number; name: string; phone: string | null; email: string | null; company: string | null; orders: number; spent: number; avatar?: string | null } | null
  history?: { from: OrderStatus | null; to: OrderStatus; at: string; source: string; comment: string | null; by: string | null }[]
  notes?: { id: number; text: string; at: string; by: string | null }[]
  notifications?: { kind: string; status: string; recipient: string; at: string; error: string | null }[]
  allowed?: OrderStatus[]
  editable?: boolean
  warehouse?: { state: 'picking' | 'picked' | null; by: string | null; started_at: string | null; done_at: string | null }
  /** В списке заказов: есть открытый запрос клиента на изменение */
  has_request?: boolean
}

export interface OrderList {
  items: AdminOrder[]; total: number; amount: number; counts: Record<OrderStatus, number>; claims?: number
  statuses: Record<OrderStatus, string>; transitions: Record<OrderStatus, OrderStatus[]>
}

export interface Identity { id: string; username: string | null; name: string | null; since: string }
export interface CustomerRow {
  id: number; name: string; phone: string | null; email: string | null; company: string | null; created_at: string
  last_seen_at: string | null; orders: number; spent: number; last_order_at: string | null; identities: Record<string, Identity>
  manager_id: number | null; manager: string | null; avatar?: string | null
  access?: 'approved' | 'pending' | 'rejected'
}
/** Статус проверки регистрации (одобрение администрацией) */
export const ACCESS_LABEL: Record<string, string> = { approved: 'Одобрен', pending: 'Ждёт одобрения', rejected: 'Отклонён' }
export interface CustomerFull {
  id: number; name: string; phone: string | null; email: string | null; company: string | null; notes: string | null; avatar?: string | null
  /** ИП, в которой состоит клиент: состав и адреса — только просмотр */
  org?: (import('./types').OrgInfo & { role: 'owner' | 'member'; all_points: boolean; point_ids: number[] }) | null
  discount_pct?: number; max_discount?: number
  created_at: string; last_seen_at: string | null; identities: Record<string, Identity>
  contacts?: { kind: 'email' | 'phone'; value: string; source: string; verified: boolean }[]
  manager_id: number | null; manager: string | null
  access?: 'approved' | 'pending' | 'rejected'; access_at?: string | null; access_by?: string | null
  stats: { orders: number; spent: number; avg: number; last_order_at: string | null; cancelled: number }
  orders: AdminOrder[]; favorites: { title: string; qty: number; orders: number }[]
  manager_notes: { id: number; text: string; at: string; by: string | null }[]
  activity: { at: string; kind: string; text: string; order_id?: number }[]
  staff: { id: number; role: 'developer' | 'owner' | 'admin' | 'manager' | 'purchasing' | 'storekeeper'; role_label: string; email: string; notify: boolean } | null
}

/** Похожий аккаунт (возможный дубль) */
export interface DuplicateRow {
  id: number; name: string; email: string | null; phone: string | null; orders: number; created_at: string
  reason: string; identities: Record<string, Identity>
}

export const PROVIDER_LABEL: Record<string, string> = { telegram: 'Telegram', vk: 'VK ID', max: 'MAX', email: 'Email' }

/** Скачивание файла с авторизацией сотрудника */
export async function downloadAdmin(path: string, query: Record<string, any>, fallbackName: string) {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, String(x))); else sp.append(k, String(v))
  }
  const res = await fetch(`/api${path}${sp.toString() ? `?${sp}` : ''}`, { headers: { Authorization: `Bearer ${tokens.staff}` } })
  if (!res.ok) throw new Error(`Ошибка ${res.status}`)
  const blob = await res.blob()
  const name = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') || '')?.[1] || fallbackName
  if (isNativeApp() && await nativeSaveFile(blob, name).catch(() => false)) return
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob); a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}

/** Вход в админку по уже выполненному входу на сайте (аккаунт связан с сотрудником) */
export async function switchToAdmin(): Promise<boolean> {
  if (!tokens.customer) return false
  try {
    const r = await api<{ token: string }>('/admin/auth/switch', { method: 'POST' })
    tokens.staff = r.token
    return true
  } catch { return false }
}

export interface StaffMe { id: number; name: string; email: string; role: 'developer' | 'owner' | 'admin' | 'manager' | 'purchasing' | 'storekeeper'; perms?: string[] }
/** Есть ли у сотрудника право (список прав приходит с сервера; разработчику доступно всё) */
export const can = (m: StaffMe | null, perm: string) => m?.role === 'developer' || !!m?.perms?.includes(perm)
let mePromise: Promise<StaffMe> | null = null
// Кэши «кто я» и «команда» привязаны к сессии сотрудника: вышли и вошли другим сотрудником в той же вкладке —
// права и роль должны быть уже его, а не прошлого
let cacheFor: string | null = null
function cacheCheck() {
  if (cacheFor !== tokens.staff) { cacheFor = tokens.staff; mePromise = null; teamPromise = null }
}
/** Текущий сотрудник (кэш на сессию сотрудника) — чтобы прятать действия, доступные только владельцу/администратору. */
export function staffMe(): Promise<StaffMe> {
  cacheCheck()
  mePromise ??= adminApi<StaffMe>('/admin/auth/me').catch((e) => { mePromise = null; throw e })
  return mePromise
}
export const canManage = (m: StaffMe | null) => m?.role === 'developer' || m?.role === 'owner' || m?.role === 'admin'

// ---------- команда: роли и список сотрудников (для «закрепить за менеджером» и фильтров)
export interface TeamMember { id: number; name: string; role: string; role_label: string }
export interface Team { me: { id: number; role: string; senior: boolean }; staff: TeamMember[]; roles: Record<string, string> }
let teamPromise: Promise<Team> | null = null
export function team(): Promise<Team> {
  cacheCheck()
  teamPromise ??= adminApi<Team>('/admin/team').catch((e) => { teamPromise = null; throw e })
  return teamPromise
}
export const salesStaff = (t: Team | null) => (t?.staff ?? []).filter((s) => s.role !== 'purchasing' && s.role !== 'storekeeper')

/** Клиент, который заказывал регулярно, но давно молчит */
export interface LostCustomer {
  id: number; name: string; company: string | null; phone: string | null; orders: number; spent: number
  last_order_at: string; usual_days: number; days_since: number; manager_id: number | null; manager: string | null
}
