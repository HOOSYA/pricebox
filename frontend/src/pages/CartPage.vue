<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useCart, usePreCart } from '@/stores/cart'
import { useAuth } from '@/stores/auth'
import { api } from '@/api/client'
import type { Quote } from '@/api/types'
import { money, plural, itemIcon, unitWord, packWord, vocab } from '@/api/format'
import QtyStepper from '@/components/QtyStepper.vue'
import Icon from '@/components/Icon.vue'
import OrderingClosed from '@/components/OrderingClosed.vue'
import { useOrdering } from '@/composables/ordering'
import { useAccess } from '@/composables/access'
import { closesText, usePreorder } from '@/composables/preorder'
import { discountOf } from '@/composables/discount'
import AccessBanner from '@/components/AccessBanner.vue'
import CustomItemSheet from '@/components/CustomItemSheet.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuth()
const orderCart = useCart()
const preCart = usePreCart()
const { preorder } = usePreorder()
// Вкладка «Предзаказ» — пока он открыт или в его корзине что-то лежит
const showTabs = computed(() => preorder.value.open || preCart.positions > 0)
const pre = computed(() => route.query.pre === '1' && showTabs.value)
const cart = computed(() => (pre.value ? preCart : orderCart))
function tab(p: boolean) { router.replace({ query: p ? { pre: '1' } : {} }) }

const changes = ref<string[]>([])
const customOpen = ref(false)
const { state: ordering, load: loadOrdering } = useOrdering()
const access = useAccess()
const disc = computed(() => discountOf(auth.customer?.discount_pct, cart.value.total))
const canOrder = computed(() => (pre.value ? preorder.value.open : !ordering.value || ordering.value.open))

// Корзина хранится на устройстве — сверяем цены и наличие с прайсом (предзаказ — с полным каталогом)
async function check() {
  const c = cart.value
  if (!c.catalogLines.length || !access.open.value) return
  try {
    const q = await api<Quote>('/cart/quote', { method: 'POST', retry: true, body: { items: c.catalogLines.map((l) => ({ product_id: l.id, qty: l.qty })), preorder: pre.value } })
    changes.value = [...changes.value, ...c.applyQuote(q)]
  } catch { /* офлайн — покажем сохранённое; сервер всё равно пересчитает при оформлении */ }
}
onMounted(() => {
  loadOrdering()
  const rn = sessionStorage.getItem('repeat_note')
  if (rn) { changes.value = [rn]; sessionStorage.removeItem('repeat_note') }
  check()
})
watch(pre, () => { changes.value = []; check() })
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-2xl px-4">
    <header class="flex items-end justify-between pb-4 pt-5">
      <h1 class="h-serif text-3xl">{{ pre ? 'Предзаказ' : 'Заказ' }}</h1>
      <button v-if="cart.positions" class="text-sm font-medium muted" @click="cart.clear()">Очистить</button>
    </header>

    <nav v-if="showTabs" class="seg mb-4" aria-label="Корзина">
      <button type="button" class="seg-item" :class="{ 'seg-on': !pre }" @click="tab(false)">
        Заказ<span v-if="orderCart.positions" class="seg-badge">{{ orderCart.positions }}</span>
      </button>
      <button type="button" class="seg-item" :class="{ 'seg-on': pre }" @click="tab(true)">
        Предзаказ<span v-if="preCart.positions" class="seg-badge">{{ preCart.positions }}</span>
      </button>
    </nav>

    <p v-if="pre && preorder.open && preorder.closes_at" class="mb-3 flex items-center gap-2 px-1 text-sm muted">
      <Icon name="calendar" :size="16" />Предзаказ принимаем {{ closesText(preorder.closes_at) }}
    </p>
    <div v-if="pre && !preorder.open && cart.positions" class="card mb-3 border-l-4 border-amber-400 p-4 text-sm">
      <p class="font-semibold">Предзаказ сейчас закрыт</p>
      <p class="mt-0.5 muted">Позиции сохранены — оформить можно, когда предзаказ снова откроется.</p>
    </div>

    <div v-if="changes.length" class="card mb-3 border-l-4 border-amber-400 p-4 text-sm">
      <p class="flex items-center gap-2 font-semibold"><Icon name="alert" :size="18" class="text-amber-500" />{{ pre ? 'Каталог обновился' : 'Прайс обновился' }}</p>
      <ul class="mt-1.5 space-y-0.5 muted"><li v-for="c in changes" :key="c">{{ c }}</li></ul>
    </div>

    <AccessBanner v-if="cart.positions" class="mb-3" />

    <div v-if="!cart.positions" class="card px-6 py-14 text-center">
      <Icon :name="pre ? 'calendar' : 'bag'" :size="40" class="mx-auto text-wine-300" />
      <p class="mt-3 font-semibold">{{ pre ? 'В предзаказе пока пусто' : 'В заказе пока пусто' }}</p>
      <p class="mt-1 text-sm muted">{{ pre ? 'Выберите позиции из полного каталога' : vocab.empty_cart }}</p>
      <RouterLink :to="pre ? '/preorder' : '/catalog'" class="btn-primary mx-auto mt-6 w-fit">{{ pre ? 'Каталог предзаказа' : 'Перейти в каталог' }}</RouterLink>
      <button v-if="pre && preorder.open" type="button" class="mx-auto mt-3 block text-sm font-semibold text-wine-700 dark:text-wine-300" @click="customOpen = true">
        Нет в каталоге? Добавить свою позицию</button>
    </div>

    <TransitionGroup v-else tag="ul" name="fade" class="space-y-3">
      <li v-for="l in cart.lines" :key="l.id" class="card flex gap-3 p-3">
        <img v-if="l.image" :src="l.image" :alt="l.title" class="h-24 w-20 shrink-0 rounded-2xl object-cover" loading="lazy" />
        <div v-else-if="l.custom" class="grid h-24 w-20 shrink-0 place-items-center rounded-2xl bg-sky-50 text-sky-600 dark:bg-sky-900/30 dark:text-sky-300"><Icon name="edit" /></div>
        <div v-else class="grid h-24 w-20 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-300 dark:bg-night-line"><Icon :name="itemIcon" /></div>
        <div class="flex min-w-0 flex-1 flex-col">
          <div class="flex items-start gap-2">
            <p class="line-clamp-2 flex-1 text-sm font-semibold leading-snug">{{ l.title }}</p>
            <button class="-mr-1 -mt-1 grid h-8 w-8 shrink-0 place-items-center rounded-full muted" aria-label="Удалить" @click="cart.remove(l.id)"><Icon name="x" :size="18" /></button>
          </div>
          <p v-if="l.custom" class="mt-0.5 text-xs muted">своя позиция · {{ l.price_unit === 'piece' ? 'шт.' : 'упак.' }} · цену назовёт менеджер</p>
          <p v-else class="mt-0.5 text-xs muted">
            <template v-if="l.pack_qty">{{ l.pack_qty }} {{ unitWord(l.pack_qty) }} в {{ packWord(l.price_unit, 'in') }}<template v-if="l.unit_price"> · </template></template>
            <template v-if="l.unit_price">{{ money(l.unit_price) }} / {{ packWord(l.price_unit, 'short') }}</template>
            <template v-else-if="pre"> · цену назовёт менеджер</template>
          </p>
          <div class="mt-auto flex items-center justify-between gap-3 pt-2">
            <QtyStepper :model-value="l.qty" size="sm" class="w-32" @update:model-value="(v) => cart.setQty(l.id, v)" />
            <p v-if="l.unit_price" class="font-bold tabular-nums text-wine-800 dark:text-wine-100">{{ money(l.unit_price * l.qty) }}</p>
          </div>
        </div>
      </li>
    </TransitionGroup>

    <button v-if="pre && preorder.open && cart.positions" type="button"
      class="mt-3 flex w-full items-center gap-3 rounded-3xl border-2 border-dashed border-wine-200 p-4 text-left transition active:bg-wine-50 dark:border-night-line dark:active:bg-night-line"
      @click="customOpen = true">
      <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="plus" :size="20" /></span>
      <span class="min-w-0"><span class="block text-sm font-semibold">Своя позиция</span>
        <span class="block text-xs muted">Нет в каталоге — опишите, менеджер найдёт</span></span>
    </button>
    <CustomItemSheet :open="customOpen" @close="customOpen = false" />

    <OrderingClosed v-if="!pre && cart.positions && ordering && !ordering.open" :state="ordering" class="mt-4" />

    <!-- Фиксированная панель итога над нижней навигацией -->
    <div v-if="cart.positions" class="hide-on-kb fixed inset-x-0 z-30 px-4" :style="{ bottom: 'calc(var(--nav-h) + var(--safe-bottom) + 8px)' }">
      <div class="card mx-auto flex max-w-2xl items-center gap-4 p-3 pl-5 shadow-lift">
        <div class="min-w-0 flex-1">
          <p class="truncate text-xs muted">{{ cart.positions }} {{ plural(cart.positions, 'позиция', 'позиции', 'позиций') }} · {{ cart.count }} упак.</p>
          <p class="flex flex-wrap items-baseline gap-x-2 text-xl font-bold tabular-nums text-wine-800 dark:text-wine-50">
            <template v-if="cart.total > 0">{{ money(disc.total) }}</template><span v-else class="text-base">Цену назовёт менеджер</span><span v-if="disc.pct && cart.total > 0" class="whitespace-nowrap text-xs font-semibold text-emerald-700 dark:text-emerald-400">−{{ disc.pct }}% <s class="font-medium muted">{{ money(cart.total) }}</s></span>
          </p>
        </div>
        <span v-if="!access.open.value" class="btn-primary pointer-events-none opacity-50">Ждём одобрения</span>
        <RouterLink v-else-if="canOrder" :to="pre ? '/checkout?pre=1' : '/checkout'" class="btn-primary">Оформить</RouterLink>
        <span v-else class="btn-primary pointer-events-none opacity-50">{{ pre ? 'Закрыт' : 'Приём закрыт' }}</span>
      </div>
    </div>
    <div v-if="cart.positions" class="h-28" />
  </main>
</template>
