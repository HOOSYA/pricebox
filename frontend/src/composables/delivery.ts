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
