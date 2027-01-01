<script setup lang="ts">
// Настройки доставки магазина: дни недели по способам, адрес самовывоза, подсказки клиенту при оформлении.
import { onMounted, reactive, ref } from 'vue'
import { adminApi } from '@/api/admin'

type T = 'internal' | 'pickup' | 'external'
interface S { days: Record<T, number[]>; pickup_address: string; notes: Record<T, string>; types: Record<T, string>; can_edit: boolean }
const s = ref<S | null>(null)
const busy = ref(false)
const msg = reactive({ ok: '', err: '' })
const WD = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const ORDER: T[] = ['internal', 'pickup', 'external']
const PH: Record<T, string> = {
  internal: 'Например: привозим с 10 до 18, время не выбирается',
  pickup: 'Например: вход со двора, позвоните за 15 минут',
  external: 'Курьера или такси вы заказываете сами.\nВ комментарии к доставке обязательно укажите ИП.\nЗаказывайте машину под объём вашего товара.',
}

onMounted(async () => { try { s.value = await adminApi<S>('/admin/delivery-settings') } catch (e) { msg.err = (e as Error).message } })

async function save(body: Partial<Pick<S, 'days' | 'pickup_address' | 'notes'>>) {
  busy.value = true; msg.ok = ''; msg.err = ''
  try { s.value = await adminApi<S>('/admin/delivery-settings', { method: 'PUT', body }); msg.ok = 'Сохранено' }
  catch (e) { msg.err = (e as Error).message } finally { busy.value = false }
}
function toggle(t: T, i: number) {
  if (!s.value) return
  const cur = s.value.days[t]
  save({ days: { [t]: cur.includes(i) ? cur.filter((x) => x !== i) : [...cur, i] } as Record<T, number[]> })
}
</script>

<template>
  <div v-if="s" class="grid gap-4">
    <section v-for="t in ORDER" :key="t" class="card p-5">
      <h2 class="font-semibold">{{ s.types[t] }}</h2>
      <p class="mt-0.5 text-sm muted">Дни, которые клиент может выбрать датой получения. Ни одного дня — способ скрыт.</p>
      <div class="mt-3 grid grid-cols-7 gap-1.5">
        <button v-for="(w, i) in WD" :key="i" type="button" :aria-pressed="s.days[t].includes(i)" :disabled="!s.can_edit || busy"
          class="h-11 rounded-xl text-sm font-semibold transition disabled:opacity-60"
          :class="s.days[t].includes(i) ? 'bg-wine-700 text-white' : 'bg-wine-50 muted dark:bg-night-line'" @click="toggle(t, i)">{{ w }}</button>
      </div>
      <label v-if="t === 'pickup'" class="mt-4 block"><span class="mb-1 block text-xs font-medium muted">Адрес самовывоза</span>
        <input v-model="s.pickup_address" class="input" maxlength="300" :disabled="!s.can_edit" placeholder="Например: Циолковского 10Б — склад"
          @change="save({ pickup_address: s.pickup_address })" /></label>
      <label class="mt-4 block"><span class="mb-1 block text-xs font-medium muted">Подсказка клиенту при оформлении — каждая строка отдельным пунктом</span>
        <textarea v-model="s.notes[t]" class="input h-24 resize-none py-3" maxlength="1000" :disabled="!s.can_edit" :placeholder="PH[t]"
          @change="save({ notes: { [t]: s.notes[t] } as Record<T, string> })" /></label>
    </section>
    <p v-if="!s.can_edit" class="text-sm muted">Менять может сотрудник с правом «Настройки доставки».</p>
    <p v-if="msg.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.err }}</p>
    <p v-if="msg.ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.ok }}</p>
  </div>
  <p v-else-if="msg.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.err }}</p>
</template>
