import { computed, ref } from 'vue'
import type { PackWords, Product, Vocab } from './types'

/** Слова интерфейса. Ядро говорит «шт.» и «упаковка»; модуль отрасли может заменить любое слово
 * («стебель», «банч», «Длина стебля»). Приходят с сервера в /public/info (vocab) — тут только запасные. */
export const vocab = ref<Vocab>({
  unit: ['шт.', 'шт.', 'шт.'], per_unit: 'шт.', unit_short: 'шт.', price_per_unit: 'Цена за шт.', icon: 'box',
  units: { piece: 'штука', pack: 'упаковка' },
  packs: { pack: { name: 'упаковка', in: 'упаковке', for: 'упаковку', short: 'упак.', forms: ['упаковка', 'упаковки', 'упаковок'] } },
  length: null, kind: 'Тип товара', kind_hint: '', variety: 'Модель / артикул', variety_short: 'Модель', variety_hint: '',
  country_hint: '', pack_qty: 'Штук в упаковке', pack_qty_short: 'В упаковке',
  empty_cart: 'Добавьте товары из каталога', claim_hint: 'Брак, недовложение, пересорт — сообщите с фото',
})
export const unitWord = (n: number) => plural(n, ...(vocab.value.unit as [string, string, string]))
export const perUnit = computed(() => vocab.value.per_unit)
export const perUnitShort = computed(() => vocab.value.unit_short)
export const itemIcon = computed(() => vocab.value.icon)
/** Упаковка по единице продажи товара: name «банч», in «в банче», for «за банч», short «банч» */
export const packWord = (unit: string | null | undefined, form: keyof PackWords = 'name') =>
  (vocab.value.packs[unit || ''] || vocab.value.packs.pack)[form] as string

const rub = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
export const money = (n: number | null | undefined) => (n == null ? '—' : `${rub.format(n)} ₽`)


export function plural(n: number, one: string, few: string, many: string) {
  const m10 = n % 10, m100 = n % 100
  if (m10 === 1 && m100 !== 11) return one
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few
  return many
}

/** «25 стеблей в банче», «10 шт. в упаковке» — фасовка понятным языком */
export function packLabel(p: Pick<Product, 'pack_qty' | 'price_unit'>) {
  if (!p.pack_qty) return null
  const where = packWord(p.price_unit, 'in')
  return `${p.pack_qty} ${unitWord(p.pack_qty)} в ${where}`
}

/** Цена упаковки; если её нет в прайсе — считаем из цены за единицу */
export function packPrice(p: Pick<Product, 'price_per_pack' | 'price_per_stem' | 'pack_qty'>) {
  if (p.price_per_pack != null) return p.price_per_pack
  if (p.price_per_stem != null && p.pack_qty) return Math.round(p.price_per_stem * p.pack_qty * 100) / 100
  return p.price_per_stem
}

const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
export function dayMonth(iso: string | null | undefined) {
  if (!iso) return ''
  const d = new Date(iso)
  return `${String(d.getDate()).padStart(2, '0')} ${MONTHS[d.getMonth()]}`
}
export function dateTime(iso: string | null | undefined) {
  if (!iso) return ''
  return new Date(iso).toLocaleString('ru-RU', { day: '2-digit', month: 'long', hour: '2-digit', minute: '2-digit' })
}
