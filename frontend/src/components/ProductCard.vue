<script setup lang="ts">
import { computed } from 'vue'
import type { Product } from '@/api/types'
import { money, packLabel, packPrice, packWord, itemIcon, vocab, perUnit } from '@/api/format'
import { useCart } from '@/stores/cart'
import { useInfo } from '@/stores/info'
import { useAuth } from '@/stores/auth'
import { haptic } from '@/composables/telegram'
import QtyStepper from './QtyStepper.vue'
import Icon from './Icon.vue'

const props = defineProps<{ product: Product }>()
const cart = useCart()
const info = useInfo()
const auth = useAuth()
const p = computed(() => props.product)
const qty = computed({
  get: () => cart.qtyOf(p.value.id),
  set: (v: number) => cart.set(p.value, v, info.info?.price?.version_id ?? null),
})
const pack = computed(() => packLabel(p.value))
const packSum = computed(() => packPrice(p.value))
// Цена за единицу показывается крупно, только если в прайсе есть фасовка
const perStem = computed(() => p.value.pack_qty && p.value.pack_qty > 1 && p.value.price_per_stem != null)
function add() { haptic('success'); qty.value = 1 }
</script>

<template>
  <article class="card flex flex-col overflow-hidden">
    <div class="relative aspect-[4/5] w-full shrink-0 overflow-hidden bg-wine-50 dark:bg-night-line">
      <img v-if="p.image?.card" :src="p.image.card" :alt="p.title" loading="lazy" decoding="async" style="filter: saturate(1.08) contrast(1.02)"
        width="400" height="500" class="absolute inset-0 h-full w-full object-cover" />
      <div v-else class="absolute inset-0 grid place-items-center text-wine-300 dark:text-wine-800"><Icon :name="itemIcon" :size="48" /></div>
      <span v-if="p.is_new" class="absolute left-2.5 top-2.5 rounded-full bg-wine-700/90 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-white backdrop-blur">Новинка</span>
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
        <p v-if="p.price_hidden" class="flex items-center gap-1.5 text-sm font-medium muted">
          <Icon :name="auth.isAuthed ? 'clock' : 'user'" :size="16" />{{ auth.isAuthed ? 'Цена после одобрения' : 'Цена после входа' }}
        </p>
        <template v-else-if="perStem">
          <p class="text-lg font-bold tabular-nums text-wine-800 dark:text-wine-100">{{ money(p.price_per_stem) }}<span class="text-xs font-medium muted"> / {{ perUnit }}</span></p>
          <p class="text-xs tabular-nums muted">{{ money(packSum) }} за {{ packWord(p.price_unit, 'for') }}</p>
        </template>
        <p v-else class="text-lg font-bold tabular-nums text-wine-800 dark:text-wine-100">{{ money(packSum) }}<span class="text-xs font-medium muted"> / шт.</span></p>
      </div>
      <template v-if="p.price_hidden" />
      <QtyStepper v-else-if="qty > 0" v-model="qty" size="sm" />
      <button v-else type="button" class="btn-primary h-10 text-sm" @click="add"><Icon name="plus" :size="18" />В заказ</button>
    </div>
  </article>
</template>
