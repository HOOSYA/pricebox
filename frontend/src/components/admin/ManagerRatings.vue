<script setup lang="ts">
// Рейтинг менеджеров — только по оценкам клиентов (1–5 после завершения заказа).
// Видящие всех клиентов — видят всех менеджеров; менеджер — только свой рейтинг.
import { onMounted, ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import { dateTime } from '@/api/format'
import Icon from '@/components/Icon.vue'

interface Row {
  staff_id: number; name: string; active: boolean; count: number; avg: number; dist: number[]
  recent: { order_id: number; number: number; rating: number; comment: string; customer: string | null; at: string }[]
}
const rows = ref<Row[]>([])
const seeAll = ref(false)
const days = ref(0)
const loaded = ref(false)
const open = ref<number | null>(null)
async function load() {
  try {
    const r = await adminApi<{ items: Row[]; see_all: boolean }>('/admin/ratings', { query: { days: days.value || undefined } })
    rows.value = r.items; seeAll.value = r.see_all
  } catch { rows.value = [] } finally { loaded.value = true }
}
onMounted(load)
watch(days, load)
const PERIODS = [{ v: 0, l: 'Всё время' }, { v: 90, l: '90 дней' }, { v: 30, l: '30 дней' }]
</script>

<template>
  <section class="card mt-6 p-5">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 class="font-semibold">{{ seeAll ? 'Рейтинг менеджеров' : 'Мой рейтинг' }}</h2>
        <p class="text-xs muted">По оценкам клиентов после завершения заказа</p>
      </div>
      <div class="flex gap-1 rounded-xl bg-wine-50 p-1 dark:bg-night-line">
        <button v-for="p in PERIODS" :key="p.v" class="h-8 rounded-xl px-3 text-xs font-semibold" :class="days === p.v ? 'bg-white shadow-sm dark:bg-night-card' : 'muted'" @click="days = p.v">{{ p.l }}</button>
      </div>
    </div>
    <p v-if="loaded && !rows.length" class="mt-4 rounded-2xl bg-wine-50/60 p-4 text-sm muted dark:bg-night-line/50">
      Оценок пока нет. Клиент получает просьбу оценить заказ в Telegram и на странице заказа, когда заказ завершён.
    </p>
    <ul class="mt-4 divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="(r, i) in rows" :key="r.staff_id" class="py-3">
        <button class="flex w-full items-center gap-3 text-left" @click="open = open === r.staff_id ? null : r.staff_id">
          <span v-if="seeAll" class="w-5 text-center text-sm font-bold tabular-nums muted">{{ i + 1 }}</span>
          <span class="min-w-0 flex-1">
            <span class="block truncate font-medium" :class="r.active ? '' : 'muted line-through'">{{ r.name }}</span>
            <span class="mt-1 flex h-1.5 w-full max-w-[220px] overflow-hidden rounded-full bg-wine-50 dark:bg-night-line" :title="r.dist.map((n, k) => `${k + 1}★: ${n}`).join(', ')">
              <span v-for="(n, k) in [...r.dist].reverse()" :key="k" :style="{ width: (n / r.count * 100) + '%' }"
                :class="['bg-emerald-500', 'bg-lime-400', 'bg-amber-400', 'bg-orange-500', 'bg-red-500'][k]" />
            </span>
          </span>
          <span class="text-right">
            <span class="flex items-center justify-end gap-1 text-lg font-bold tabular-nums" :class="r.avg < 4 ? 'text-red-600 dark:text-red-300' : 'text-amber-600 dark:text-amber-300'">
              <Icon name="star" :size="18" class="fill-current" />{{ r.avg.toFixed(1) }}
            </span>
            <span class="block text-xs muted">{{ r.count }} оцен.</span>
          </span>
        </button>
        <ul v-if="open === r.staff_id" class="mt-3 space-y-2 pl-0 sm:pl-8">
          <li v-if="!r.recent.length" class="text-sm muted">Отзывов с комментарием нет</li>
          <li v-for="c in r.recent" :key="c.order_id" class="rounded-2xl bg-wine-50/60 p-3 text-sm dark:bg-night-line/50">
            <p><span class="font-semibold text-amber-600 dark:text-amber-300">{{ '★'.repeat(c.rating) }}</span> «{{ c.comment }}»</p>
            <RouterLink :to="`/admin/orders/${c.order_id}`" class="text-xs muted hover:underline">Заказ №{{ c.number }}<template v-if="c.customer"> · {{ c.customer }}</template> · {{ dateTime(c.at) }}</RouterLink>
          </li>
        </ul>
      </li>
    </ul>
  </section>
</template>
