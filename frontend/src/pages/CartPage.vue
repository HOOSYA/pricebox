<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useCart } from '@/stores/cart'
import { api } from '@/api/client'
import type { Quote } from '@/api/types'
import { money, plural, itemIcon, unitWord, packWord, vocab } from '@/api/format'
import QtyStepper from '@/components/QtyStepper.vue'
import Icon from '@/components/Icon.vue'
import OrderingClosed from '@/components/OrderingClosed.vue'
import { useOrdering } from '@/composables/ordering'
import { useAccess } from '@/composables/access'
import AccessBanner from '@/components/AccessBanner.vue'

const cart = useCart()
const changes = ref<string[]>([])
const { state: ordering, load: loadOrdering } = useOrdering()
const access = useAccess()

// Корзина хранится на устройстве — сверяем цены и наличие с актуальным прайсом
onMounted(async () => {
  loadOrdering()
  const rn = sessionStorage.getItem('repeat_note')
  if (rn) { changes.value = [rn]; sessionStorage.removeItem('repeat_note') }
  if (!cart.positions || !access.open.value) return
  try {
    const q = await api<Quote>('/cart/quote', { method: 'POST', body: { items: cart.lines.map((l) => ({ product_id: l.id, qty: l.qty })) } })
    changes.value = [...changes.value, ...cart.applyQuote(q)]
  } catch { /* офлайн — покажем сохранённое; сервер всё равно пересчитает при оформлении */ }
})
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-2xl px-4">
    <header class="flex items-end justify-between py-5">
      <h1 class="h-serif text-3xl">Заказ</h1>
      <button v-if="cart.positions" class="text-sm font-medium muted" @click="cart.clear()">Очистить</button>
    </header>

    <div v-if="changes.length" class="card mb-3 border-l-4 border-amber-400 p-4 text-sm">
      <p class="flex items-center gap-2 font-semibold"><Icon name="alert" :size="18" class="text-amber-500" />Прайс обновился</p>
      <ul class="mt-1.5 space-y-0.5 muted"><li v-for="c in changes" :key="c">{{ c }}</li></ul>
    </div>

    <AccessBanner v-if="cart.positions" class="mb-3" />

    <div v-if="!cart.positions" class="card px-6 py-14 text-center">
      <Icon name="bag" :size="40" class="mx-auto text-wine-300" />
      <p class="mt-3 font-semibold">В заказе пока пусто</p>
      <p class="mt-1 text-sm muted">{{ vocab.empty_cart }}</p>
      <RouterLink to="/catalog" class="btn-primary mx-auto mt-6 w-fit">Перейти в каталог</RouterLink>
    </div>

    <TransitionGroup v-else tag="ul" name="fade" class="space-y-3">
      <li v-for="l in cart.lines" :key="l.id" class="card flex gap-3 p-3">
        <img v-if="l.image" :src="l.image" :alt="l.title" class="h-24 w-20 shrink-0 rounded-2xl object-cover" loading="lazy" />
        <div v-else class="grid h-24 w-20 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" /></div>
        <div class="flex min-w-0 flex-1 flex-col">
          <div class="flex items-start gap-2">
            <p class="line-clamp-2 flex-1 text-sm font-semibold leading-snug">{{ l.title }}</p>
            <button class="-mr-1 -mt-1 grid h-8 w-8 shrink-0 place-items-center rounded-full muted" aria-label="Удалить" @click="cart.remove(l.id)"><Icon name="x" :size="18" /></button>
          </div>
          <p class="mt-0.5 text-xs muted">
            <template v-if="l.pack_qty">{{ l.pack_qty }} {{ unitWord(l.pack_qty) }} в {{ packWord(l.price_unit, 'in') }} · </template>{{ money(l.unit_price) }} / {{ packWord(l.price_unit, 'short') }}
          </p>
          <div class="mt-auto flex items-center justify-between gap-3 pt-2">
            <QtyStepper :model-value="l.qty" size="sm" class="w-32" @update:model-value="(v) => cart.setQty(l.id, v)" />
            <p class="font-bold tabular-nums text-wine-800 dark:text-wine-100">{{ money(l.unit_price * l.qty) }}</p>
          </div>
        </div>
      </li>
    </TransitionGroup>

    <!-- Фиксированная панель итога над нижней навигацией -->
    <OrderingClosed v-if="cart.positions && ordering && !ordering.open" :state="ordering" class="mb-4" />
    <div v-if="cart.positions" class="hide-on-kb fixed inset-x-0 z-30 px-4" :style="{ bottom: 'calc(var(--nav-h) + var(--safe-bottom) + 8px)' }">
      <div class="card mx-auto flex max-w-2xl items-center gap-4 p-3 pl-5 shadow-lift">
        <div class="min-w-0 flex-1">
          <p class="text-xs muted">{{ cart.positions }} {{ plural(cart.positions, 'позиция', 'позиции', 'позиций') }} · {{ cart.count }} упак.</p>
          <p class="text-xl font-bold tabular-nums text-wine-800 dark:text-wine-50">{{ money(cart.total) }}</p>
        </div>
        <span v-if="!access.open.value" class="btn-primary pointer-events-none opacity-50">Ждём одобрения</span>
        <RouterLink v-else-if="!ordering || ordering.open" to="/checkout" class="btn-primary">Оформить заказ</RouterLink>
        <span v-else class="btn-primary pointer-events-none opacity-50">Приём закрыт</span>
      </div>
    </div>
    <div v-if="cart.positions" class="h-28" />
  </main>
</template>
