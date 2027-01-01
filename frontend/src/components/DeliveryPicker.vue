<script setup lang="ts">
// Способ доставки и адрес: наша доставка / самовывоз / такси-курьер; адрес — одна из точек клиента или новый
import { computed, watch } from 'vue'
import type { CustomerPoint, DeliveryInput } from '@/api/types'
import { DELIVERY_TYPES, useDeliveryOptions } from '@/composables/delivery'
import Icon from './Icon.vue'

const props = withDefaults(defineProps<{ points: CustomerPoint[]; canSave?: boolean; saveLabel?: string
  /** ИП: заказ всегда для адреса организации (и при самовывозе); newAddress — владелец может добавить адрес */
  org?: boolean; newAddress?: boolean }>(),
  { canSave: true, saveLabel: 'Сохранить в мои адреса', org: false, newAddress: true })
const d = defineModel<DeliveryInput>({ required: true })
const needAddress = computed(() => !!d.value.type && (props.org || d.value.type !== 'pickup'))
const allowNew = computed(() => !props.org || (props.newAddress && d.value.type !== 'pickup'))
const isNew = computed(() => !d.value.point_id)
const opts = useDeliveryOptions()
// Способы, у которых не осталось ни одного дня, клиенту не показываем
const types = computed(() => DELIVERY_TYPES.filter((t) => opts.value?.enabled?.[t.id] ?? true))
const note = computed(() => (d.value.type && opts.value?.notes?.[d.value.type]) || '')
const WD = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс']
const daysOf = (t: string) => { const x = opts.value?.days?.[t as keyof typeof opts.value.days]; return x && x.length < 7 ? x.map((i) => WD[i]).join(', ') : '' }
watch(types, (ts) => { if (d.value.type && !ts.some((t) => t.id === d.value.type)) d.value = { ...d.value, type: undefined as unknown as DeliveryInput['type'] } })

function setType(t: DeliveryInput['type']) {
  const cur = d.value
  const auto = (props.org || t !== 'pickup') && !cur.point_id && !cur.address && props.points.length ? props.points[0].id : cur.point_id
  d.value = { ...cur, type: t, point_id: auto }
}
function pick(id: number | null) { d.value = { ...d.value, point_id: id } }
// Точку удалили в другом окне — переключаемся на новый адрес
watch(() => props.points, (ps) => { if (d.value.point_id && !ps.some((p) => p.id === d.value.point_id)) pick(null) })
</script>

<template>
  <div>
    <div class="grid gap-2" :class="types.length === 3 ? 'grid-cols-3' : types.length === 2 ? 'grid-cols-2' : 'grid-cols-1'" role="radiogroup" aria-label="Способ получения">
      <button v-for="t in types" :key="t.id" type="button" role="radio" :aria-checked="d.type === t.id"
        class="flex min-h-[84px] flex-col items-center justify-center gap-1 rounded-2xl border-2 px-1 py-2 text-center transition active:scale-[.98]"
        :class="d.type === t.id ? 'border-wine-700 bg-wine-50 text-wine-800 dark:border-wine-500 dark:bg-wine-900/30 dark:text-wine-50' : 'border-wine-100 bg-white dark:border-night-line dark:bg-night-card'"
        @click="setType(t.id)">
        <Icon :name="t.icon" :size="24" />
        <span class="text-[13px] font-semibold leading-tight">{{ t.label }}</span>
        <span class="hidden text-[11px] leading-tight muted min-[380px]:block">{{ daysOf(t.id) || t.hint }}</span>
      </button>
    </div>
    <p v-if="d.type === 'pickup' && opts?.pickup_address" class="mt-3 flex items-start gap-2 rounded-2xl bg-wine-50 p-3 text-sm dark:bg-night-line">
      <Icon name="pin" :size="18" class="mt-0.5 shrink-0" /><span><span class="block font-semibold">Забрать: {{ opts.pickup_address }}</span>
        <span class="block muted">Менеджер подскажет, когда заказ будет готов.</span></span></p>
    <div v-if="note" class="mt-3 flex items-start gap-2 rounded-2xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-800/60 dark:bg-amber-900/20 dark:text-amber-50">
      <Icon name="alert" :size="18" class="mt-0.5 shrink-0" />
      <ul class="space-y-1"><li v-for="(l, i) in note.split('\n').filter((x) => x.trim())" :key="i">{{ l }}</li></ul>
    </div>

    <template v-if="needAddress">
      <p class="mb-2 mt-4 text-xs font-medium muted">{{ d.type === 'external' ? 'Адрес магазина, куда отправить заказ' : org && d.type === 'pickup' ? 'Для какого магазина' : org ? 'Для какого адреса организации' : 'Куда везти' }}</p>
      <p v-if="org && !points.length" class="mb-2 rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-100">
        Вам пока не назначен ни один адрес — попросите владельца ИП добавить вас на адрес в профиле.</p>
      <div class="space-y-2">
        <button v-for="p in points" :key="p.id" type="button"
          class="flex w-full items-start gap-3 rounded-2xl border-2 p-3 text-left transition"
          :class="d.point_id === p.id ? 'border-wine-700 dark:border-wine-500' : 'border-wine-100 dark:border-night-line'"
          @click="pick(p.id)">
          <span class="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border-2"
            :class="d.point_id === p.id ? 'border-wine-700 dark:border-wine-400' : 'border-wine-200 dark:border-night-line'">
            <span v-if="d.point_id === p.id" class="h-2.5 w-2.5 rounded-full bg-wine-700 dark:bg-wine-400" /></span>
          <span class="min-w-0 flex-1">
            <span v-if="p.title" class="block text-sm font-semibold">{{ p.title }}</span>
            <span class="block text-sm" :class="p.title ? 'muted' : 'font-medium'">{{ p.address }}</span>
            <span v-if="p.contact_name || p.contact_phone" class="mt-0.5 block text-xs muted">Принимает: {{ [p.contact_name, p.contact_phone].filter(Boolean).join(' · ') }}</span>
          </span>
        </button>
        <button v-if="allowNew" type="button" class="flex w-full items-center gap-3 rounded-2xl border-2 p-3 text-left transition"
          :class="isNew ? 'border-wine-700 dark:border-wine-500' : 'border-dashed border-wine-200 dark:border-night-line'"
          @click="pick(null)">
          <Icon :name="isNew ? 'pin' : 'plus'" :size="20" class="shrink-0 text-wine-700 dark:text-wine-300" />
          <span class="text-sm font-semibold">{{ points.length ? 'Другой адрес' : 'Новый адрес' }}</span>
        </button>
      </div>
      <div v-if="isNew && allowNew" class="mt-3 space-y-3">
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Адрес *</span>
          <textarea v-model="d.address" class="input h-20 resize-none py-3" maxlength="1000" autocomplete="street-address"
            placeholder="Город, улица, дом, вход / этаж" /></label>
        <label class="block"><span class="mb-1 block text-xs font-medium muted">Название точки</span>
          <input v-model="d.title" class="input" maxlength="200" placeholder="Например: магазин на Ленина" /></label>
        <div class="grid grid-cols-1 gap-3 min-[420px]:grid-cols-2">
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Кто принимает</span>
            <input v-model="d.contact_name" class="input" maxlength="200" placeholder="Имя" /></label>
          <label class="block"><span class="mb-1 block text-xs font-medium muted">Телефон на точке</span>
            <input v-model="d.contact_phone" class="input" type="tel" inputmode="tel" maxlength="32" placeholder="+7 900 000-00-00" /></label>
        </div>
        <label v-if="canSave" class="flex min-h-[44px] items-center gap-3 text-sm">
          <input v-model="d.save" type="checkbox" class="h-5 w-5 accent-wine-700" />{{ saveLabel }}</label>
      </div>
    </template>
    <p v-else-if="d.type === 'pickup' && !opts?.pickup_address" class="mt-3 flex items-center gap-2 rounded-2xl bg-wine-50 p-3 text-sm dark:bg-night-line">
      <Icon name="store" :size="18" class="shrink-0" />Заберёте заказ сами — менеджер подскажет, когда он будет готов.</p>
  </div>
</template>
