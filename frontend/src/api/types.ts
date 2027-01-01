export type PriceUnit = 'stem' | 'bunch' | 'pack' | 'piece'

export interface ProductImage { thumb: string | null; card: string | null; md?: string | null; placeholder: boolean }

export interface Product {
  id: number
  title: string
  kind: string | null
  variety: string | null
  country: string | null
  color: string | null
  stem_length_cm: number | null
  pack_qty: number | null
  price_unit: PriceUnit
  price_per_stem: number | null
  price_per_pack: number | null
  /** Цены скрыты: access — одобрение регистраций (аккаунт не одобрен или гость), preorder — в предзаказе цен нет */
  price_hidden?: boolean | 'access' | 'preorder'
  is_new: boolean
  /** Подешевело: цена за упаковку в прошлом прайсе */
  prev_price?: number | null
  /** Снова в продаже после перерыва */
  is_back?: boolean
  category_ids: number[]
  image: ProductImage | null
  attributes: Record<string, unknown>
}

export interface Category { id: number; parent_id: number | null; name: string; slug: string; icon: string | null; count: number }

export interface Brand {
  name: string; title: string; short: string; tagline: string; about: string; search_hint: string; order_note: string
  accent: string; logo: string | null; phone: string; email: string; address: string
}

export interface PublicInfo {
  brand: Brand
  /** Включённые модули: flowers, supply, mailing, feedback */
  modules: string[]
  vocab?: Vocab
  title: string
  manager_name: string
  org_name: string
  telegram_bot: string | null
  bots?: { telegram: string | null; max: string | null }
  /** Правила доступа: approval — цены и заказ только одобренным аккаунтам; email_verify — подтверждение почты */
  access?: { approval: boolean; email_verify: boolean }
  price: null | {
    version_id: number
    published_at: string | null
    price_date: string | null
    arrival_date: string | null
    items: number
    new_items: number
    cheaper?: number
    back?: number
  }
}

export interface Contact { kind: 'email' | 'phone'; value: string; source: string; verified: boolean }

export interface Customer {
  id: number; name: string; phone: string | null; email: string | null; company: string | null; providers?: string[]
  access?: 'approved' | 'pending' | 'rejected'
  contacts?: Contact[]
  staff_role?: 'developer' | 'owner' | 'admin' | 'manager' | 'purchasing' | 'storekeeper' | null
  /** Персональная скидка, % — применяется к сумме заказа (в ИП — скидка организации) */
  discount_pct?: number
  /** ИП, в которой состоит аккаунт: owner — владелец, full — видит все адреса */
  org?: { id: number; name: string; role: 'owner' | 'member'; full: boolean; owner: boolean } | null
}

export interface Providers {
  email: boolean; email_password: boolean; email_magic: boolean
  telegram: boolean; telegram_widget: boolean; telegram_bot: string | null
  vk: boolean; max: boolean; max_bot: string | null
  email_verification?: boolean; approval?: boolean; password_reset?: boolean
}

export type LoginProvider = 'telegram' | 'vk' | 'max' | 'email'

/** Итог входа через провайдера: вошли / привязали / новый способ входа (выбор «создать или войти в свой») */
export type AuthResult =
  | { status: 'ok'; token: string; customer: Customer }
  | { status: 'linked'; customer: Customer }
  | { status: 'new'; ticket: string; provider: LoginProvider; provider_label: string; name: string; hint: string | null }

export interface Identity {
  id: number; provider: LoginProvider; provider_label: string; label: string; verified: boolean; password: boolean; created_at: string
}

export interface Facets {
  lengths: number[]; colors: string[]; countries: string[]; units: PriceUnit[]; price: { min: number; max: number } | null
}

export interface QuoteLine {
  product_id: number; title: string; image: string | null; pack_qty: number | null; price_unit: PriceUnit
  price_per_stem: number | null; unit_price: number; qty: number; line_total: number
}
export interface Quote { version_id: number | null; lines: QuoteLine[]; missing: number[]; total: number; missing_titles?: string[] }

export type OrderStatus = 'new' | 'accepted' | 'processing' | 'awaiting' | 'assembled' | 'done' | 'cancelled'

export type ItemStatus = 'ok' | 'check' | 'missing' | 'quality' | 'missort' | 'replace' | 'replaced' | 'removed'
export interface Replacement {
  state: 'proposed' | 'accepted' | 'declined'; product_id: number; title: string; pack_qty: number | null; price_unit: PriceUnit
  unit_price: number; qty: number; line_total: number; note: string | null; reason: string | null; image: string | null
  original_title?: string
}
export interface OrderItem {
  id: number; product_id: number | null; title: string; pack_qty: number | null; price_unit: PriceUnit
  unit_price: number; qty: number; line_total: number; image: string | null
  status?: ItemStatus; status_label?: string; status_note?: string | null; replacement?: Replacement | null
  // склад — только у сотрудников
  picked?: number | null; wh_mark?: 'short' | 'missing' | 'quality' | 'missort' | null; wh_mark_label?: string | null; wh_note?: string | null; wh_qty?: number | null
}
export const ITEM_STATUS: Record<ItemStatus, { label: string; cls: string }> = {
  ok: { label: 'В заказе', cls: '' },
  check: { label: 'Уточняется наличие', cls: 'bg-sky-50 text-sky-800 dark:bg-sky-900/30 dark:text-sky-200' },
  missing: { label: 'Не приехал', cls: 'bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300' },
  quality: { label: 'Брак', cls: 'bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300' },
  missort: { label: 'Пересорт', cls: 'bg-amber-50 text-amber-800 dark:bg-amber-900/30 dark:text-amber-200' },
  replace: { label: 'Предложена замена', cls: 'bg-violet-50 text-violet-800 dark:bg-violet-900/30 dark:text-violet-200' },
  replaced: { label: 'Заменён', cls: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' },
  removed: { label: 'Убран из заказа', cls: 'bg-wine-50 text-ink-soft dark:bg-night-line' },
}
export interface Photo { url: string; thumb: string; w: number; h: number }
export interface ChatMessage {
  id: number; author: 'customer' | 'staff' | 'system'; text: string; at: string; read: boolean; by: string | null
  attachments: Photo[]; kind: 'text' | 'claim'
  source?: 'web' | 'telegram' | 'max'; order_id?: number | null; order_number?: number | null
  /** ИП: кто из людей организации написал */
  who?: string | null; customer_id?: number
}
export interface OrgPoint { id: number; title: string; address: string }
/** Ветка чата заказа ИП */
export interface OrgThread {
  id: number; number: number; status: OrderStatus; status_label: string; total: number; created_at: string
  point: OrgPoint | null; person?: string | null; customer_id?: number; mine?: boolean
  in_common: boolean; can_toggle?: boolean; archived: boolean; unread: number; last_at?: string | null
}
/** Чаты ИП: общий чат + ветки заказов */
export interface OrgChats {
  id: number; name: string; common: { unread: number; last_at?: string | null }; threads: OrgThread[]
  points?: OrgPoint[]; role?: string; full?: boolean
}
export interface OrgMember {
  id: number; customer_id: number; name: string; phone: string | null; role: 'owner' | 'member'; role_label: string
  all_points: boolean; point_ids: number[]; since: string
}
export interface OrgInvite { id: number; label: string; point_ids: number[]; all_points: boolean; created_at: string; expires_at: string; url?: string }
export interface OrgInfo {
  id: number; name: string; inn: string | null; owner_id: number; points: OrgPoint[]
  me?: { role: 'owner' | 'member'; role_label: string; all_points: boolean; point_ids: number[]; owner: boolean; full: boolean }
  members?: OrgMember[]; invites?: OrgInvite[]
}
/** Заказ, к которому можно отнести сообщение общего чата */
export interface ChatOrder { id: number; number: number; status: OrderStatus }

export type DeliveryType = 'internal' | 'pickup' | 'external'
export interface Delivery {
  type: DeliveryType; type_label: string; point_id: number | null; title: string | null; address: string | null
  note: string | null; contact_name?: string | null; contact_phone?: string | null
}
export interface CustomerPoint {
  id: number; title: string; address: string; contact_name: string | null; contact_phone: string | null
  note: string | null; last_used_at: string | null
}
export interface DeliveryInput {
  type: DeliveryType; point_id?: number | null; address?: string; title?: string
  contact_name?: string; contact_phone?: string; note?: string; save?: boolean
}

export interface Order {
  id: number; number: number; status: OrderStatus; status_label: string; created_at: string; updated_at: string
  total: number; contact: { name?: string; phone?: string; company?: string | null; email?: string | null }
  /** Сумма позиций без скидки и скидка, % */
  subtotal?: number; discount_pct?: number
  /** order — обычный заказ, preorder — предзаказ */
  kind?: 'order' | 'preorder'; preorder_round?: string | null
  comment: string | null; desired_date: string | null; customer_id: number; positions: number
  delivery?: Delivery | null
  telegram: { id: string; username: string | null } | null
  decisions?: number; problems?: number; unread?: number
  rating?: number | null; rating_comment?: string | null; rated_at?: string | null
  claim_status?: 'open' | 'resolved' | null; claim_at?: string | null
  can_claim?: boolean; can_rate?: boolean; claim_reasons?: Record<string, string>
  /** Заказ ИП: адрес организации и ветка чата (chat_in_common — видна в общем чате ИП) */
  org_id?: number; point_id?: number | null; chat_in_common?: boolean; mine?: boolean; can_toggle_chat?: boolean; can_act?: boolean
  items?: OrderItem[]
  history?: { from?: OrderStatus | null; to: OrderStatus; at: string; source?: string; comment?: string | null; by?: string | null }[]
  /** Что клиент может сам: direct — сразу, request — запросом менеджеру, null — только через чат */
  can?: Record<ClientAction, 'direct' | 'request' | null>
  /** Открытый запрос на изменение или последний решённый (за неделю) */
  change_request?: ChangeRequest | null
}

export type ClientAction = 'items_add' | 'items_remove' | 'cancel' | 'delivery'
export interface ChangeRequest {
  id: number; kind: 'items' | 'cancel' | 'delivery'; status: 'pending' | 'applied' | 'rejected'; status_label: string
  created_at: string; decided_at: string | null; comment: string | null
  /** «добавить: Роза × 2», «убрать: …», «дата: 5 января → 7 января» */
  lines: string[]
  /** Только в CRM */
  by?: string | null; cancel?: boolean; can_apply?: boolean; block_reason?: string | null
  items?: { changes: { id: number; title: string; from: number; to: number }[]; add: { product_id: number; title: string; qty: number; unit_price: number }[] } | null
  delivery?: { date?: { from: string | null; to: string | null }; delivery?: { from: Delivery | null; to: Delivery | null } } | null
}

export const ORDER_STATUS: Record<OrderStatus, { label: string; cls: string }> = {
  new: { label: 'Новый', cls: 'bg-wine-700 text-white dark:bg-wine-600' },
  accepted: { label: 'Принят', cls: 'bg-sky-100 text-sky-800 dark:bg-sky-900/50 dark:text-sky-200' },
  processing: { label: 'В обработке', cls: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200' },
  awaiting: { label: 'Ожидает подтверждения', cls: 'bg-violet-100 text-violet-800 dark:bg-violet-900/40 dark:text-violet-200' },
  assembled: { label: 'Собран', cls: 'bg-teal-100 text-teal-800 dark:bg-teal-900/40 dark:text-teal-200' },
  done: { label: 'Завершён', cls: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200' },
  cancelled: { label: 'Отменён', cls: 'bg-stone-200 text-stone-600 dark:bg-stone-800 dark:text-stone-300' },
}

export interface PackWords { name: string; in: string; for: string; short: string; forms: string[] }
/** Слова интерфейса: ядро + включённые модули (сервер: app.modules.vocab) */
export interface Vocab {
  unit: string[]; per_unit: string; unit_short: string; price_per_unit: string; icon: string
  units: Record<string, string>; packs: Record<string, PackWords>
  length: string | null; kind: string; kind_hint: string; variety: string; variety_short: string; variety_hint: string
  country_hint: string; pack_qty: string; pack_qty_short: string; empty_cart: string; claim_hint: string
}
