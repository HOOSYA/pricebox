import { ref } from 'vue'
import { api } from '@/api/client'
import type { Delivery, DeliveryInput, DeliveryType } from '@/api/types'

export const DELIVERY_TYPES: { id: DeliveryType; label: string; hint: string; icon: string }[] = [
  { id: 'internal', label: 'Наша доставка', hint: 'Привезём по адресу', icon: 'truck' },
  { id: 'pickup', label: 'Самовывоз', hint: 'Заберёте со склада', icon: 'store' },
  { id: 'external', label: 'Такси / курьер', hint: 'Отправим по адресу', icon: 'car' },
]
export const deliveryIcon = (t?: string | null) => DELIVERY_TYPES.find((x) => x.id === t)?.icon ?? 'truck'

/** Можно ли отправлять: самовывоз — всегда, доставка — с точкой или адресом */
export function deliveryValid(d: DeliveryInput | null, org = false): boolean {
  if (!d?.type) return false
  if (org && d.type === 'pickup') return !!d.point_id  // ИП: заказ всегда для одного из адресов организации
  if (d.type === 'pickup') return true
  return !!d.point_id || (d.address ?? '').trim().length >= 3
}

/** Только нужные серверу поля */
export function deliveryBody(d: DeliveryInput, org = false): DeliveryInput {
  if (d.type === 'pickup') return org && d.point_id ? { type: 'pickup', point_id: d.point_id } : { type: 'pickup' }
  if (d.point_id) return { type: d.type, point_id: d.point_id }
  return {
    type: d.type, address: (d.address ?? '').trim(), title: (d.title ?? '').trim(),
    contact_name: (d.contact_name ?? '').trim(), contact_phone: (d.contact_phone ?? '').trim(), save: org || !!d.save,
  }
}

/** «Магазин на Ленина, ул. Ленина 5» */
export function deliveryPlace(d: Delivery | null | undefined): string {
  if (!d || d.type === 'pickup') return ''
  return [d.title, d.address].filter(Boolean).join(', ')
}

// ---------- Настройки доставки магазина: дни, адрес склада, подсказки ----------

export interface DeliveryOptions {
  days: Record<DeliveryType, number[]>  // 0 = пн … 6 = вс
  enabled: Record<DeliveryType, boolean>
  pickup_address: string
  notes: Record<DeliveryType, string>
}
const opts = ref<DeliveryOptions | null>(null)
let loading: Promise<void> | null = null
export function useDeliveryOptions() {
  if (!opts.value && !loading) {
    loading = api<DeliveryOptions>('/delivery/options', { retry: true })
      .then((o) => { opts.value = o })
      .catch(() => { /* без настроек — все дни, без подсказок */ })
      .finally(() => { loading = null })
  }
  return opts
}
/** День недели даты 0 = пн … 6 = вс */
export const weekday = (d: Date) => (d.getDay() + 6) % 7
