<script setup lang="ts">
import { computed, inject } from 'vue'
import type { Product } from '@/api/types'
import { money, packLabel, packPrice, packWord, itemIcon, vocab, perUnit } from '@/api/format'
import { useCart, type CartStore } from '@/stores/cart'
import { useInfo } from '@/stores/info'
import { useAuth } from '@/stores/auth'
import { haptic } from '@/composables/telegram'
import QtyStepper from './QtyStepper.vue'
import Icon from './Icon.vue'
import { openPhotos } from '@/composables/viewer'

const props = defineProps<{ product: Product }>()
// Каталог предзаказа подставляет свою корзину (provide 'cart'), обычный — корзину заказа
const cart = inject<CartStore | null>('cart', null) ?? useCart()
const preorder = computed(() => cart.kind === 'pre')
const info = useInfo()
const auth = useAuth()
const p = computed(() => props.product)
const qty = computed({
  get: () => cart.qtyOf(p.value.id),
  set: (v: number) => cart.set(p.value, v, preorder.value ? null : info.info?.price?.version_id ?? null),
})
// Цены закрыты одобрением регистраций — заказать нельзя; в предзаказе без цены — можно, цену назовёт менеджер
const locked = computed(() => p.value.price_hidden === true || p.value.price_hidden === 'access')
const noPrice = computed(() => !locked.value && packSum.value == null)
const drop = computed(() => {
  const old = p.value.prev_price, cur = packSum.value
  return old && cur && old > cur ? Math.round((1 - cur / old) * 100) : 0
})
const pack = computed(() => packLabel(p.value))
const packSum = computed(() => packPrice(p.value))
// Цена за единицу показывается крупно, только если в прайсе есть фасовка
const perStem = computed(() => p.value.pack_qty && p.value.pack_qty > 1 && p.value.price_per_stem != null)
function add() { haptic('success'); qty.value = 1 }
</script>

<template>
  <article class="card flex flex-col overflow-hidden [content-visibility:auto] [contain-intrinsic-size:auto_360px]">
    <div class="no-save relative aspect-[4/5] w-full shrink-0 overflow-hidden bg-wine-50 dark:bg-night-line" :class="{ 'cursor-zoom-in': p.image?.card }"
      @click="p.image?.card && openPhotos(p.id, p.title, p.image.card)">
      <!-- телефон (две колонки) берёт средний размер ~420 px, широкий экран — card 640 px -->
      <img v-if="p.image?.card" :src="p.image.card" :srcset="p.image.md && p.image.md !== p.image.card ? `${p.image.md} 420w, ${p.image.card} 640w` : undefined"
        sizes="(min-width: 1024px) 280px, (min-width: 640px) 33vw, 36vw" :alt="p.title" loading="lazy" decoding="async" style="filter: saturate(1.08) contrast(1.02)"
        width="400" height="500" draggable="false" class="absolute inset-0 h-full w-full object-cover" />
      <div v-else class="absolute inset-0 grid place-items-center text-wine-300 dark:text-wine-800"><Icon :name="itemIcon" :size="48" /></div>
      <div class="absolute left-2 top-2 flex flex-col items-start gap-1">
        <span v-if="p.is_new" class="badge-img bg-wine-700/90">Новинка</span>
        <span v-if="drop" class="badge-img bg-emerald-600/90"><Icon name="arrow-down" :size="12" />{{ drop }}%</span>
        <span v-else-if="p.is_back" class="badge-img bg-sky-700/85">Снова в продаже</span>
      </div>
    </div>
    <div class="flex flex-1 flex-col gap-2 p-3 sm:p-4">
      <h3 class="line-clamp-2 min-h-[2.75em] text-[15px] font-semibold leading-snug text-ink dark:text-white">{{ p.title }}</h3>
      <ul class="flex flex-wrap gap-x-3 gap-y-1 text-xs muted">
        <li v-if="p.stem_length_cm && vocab.length" class="flex items-center gap-1"><Icon name="ruler" :size="13" />{{ p.stem_length_cm }} см</li>
        <li v-if="p.country" class="flex items-center gap-1"><Icon name="globe" :size="13" />{{ p.country }}</li>
        <li v-if="pack" class="flex items-center gap-1"><Icon name="box" :size="13" />{{ pack }}</li>
      </ul>
      <div class="mt-auto flex min-h-[3rem] flex-col justify-end pt-1">
        <!-- Цены закрыты, пока аккаунт не одобрен (включено одобрение регистраций) -->
        <p v-if="locked" class="flex items-center gap-1.5 text-sm font-medium muted">
          <Icon :name="auth.isAuthed ? 'clock' : 'user'" :size="16" />{{ auth.isAuthed ? 'Цена после одобрения' : 'Цена после входа' }}
        </p>
        <p v-else-if="noPrice" class="text-sm font-medium muted">Цену назовёт менеджер</p>
        <template v-else-if="perStem">
          <p class="text-lg font-bold tabular-nums text-wine-800 dark:text-wine-100">{{ money(p.price_per_stem) }}<span class="text-xs font-medium muted"> / {{ perUnit }}</span></p>
          <p class="text-xs tabular-nums muted">{{ money(packSum) }} за {{ packWord(p.price_unit, 'for') }}</p>
          <p v-if="drop" class="text-xs tabular-nums muted">было <s>{{ money(p.prev_price) }}</s></p>
        </template>
        <template v-else>
          <p v-if="drop" class="text-xs tabular-nums muted"><s>{{ money(p.prev_price) }}</s></p>
          <p class="text-lg font-bold tabular-nums text-wine-800 dark:text-wine-100">{{ money(packSum) }}<span class="text-xs font-medium muted"> / шт.</span></p>
        </template>
        <p v-if="preorder && !locked && !noPrice" class="mt-0.5 text-[11px] muted">по последнему прайсу</p>
      </div>
      <template v-if="locked" />
      <QtyStepper v-else-if="qty > 0" v-model="qty" size="sm" />
      <button v-else type="button" class="btn-primary h-10 whitespace-nowrap px-3 text-sm" @click="add"><Icon name="plus" :size="18" class="shrink-0" />{{ preorder ? 'В предзаказ' : 'В заказ' }}</button>
    </div>
  </article>
</template>
