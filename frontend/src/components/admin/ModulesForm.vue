<script setup lang="ts">
// Модули: дополнительные возможности, включаются под задачи компании. Платные — по ключу издателя.
import { computed, onMounted, ref } from 'vue'
import { adminApi } from '@/api/admin'
import { useInfo } from '@/stores/info'
import Icon from '@/components/Icon.vue'

interface Mod { key: string; title: string; text: string; on: boolean; paid: boolean; licensed: boolean; until: string | null }
interface Lic { id: string; to: string; modules: string[]; exp: string | null }
interface State { items: Mod[]; install_id: string | null; licenses: Lic[] }
const st = ref<State | null>(null)
const busy = ref('')
const err = ref('')
const ok = ref('')
const key = ref('')
const copied = ref(false)
const info = useInfo()
const hasPaid = computed(() => !!st.value?.items.some((m) => m.paid) || !!st.value?.licenses.length)
const titleOf = (k: string) => st.value?.items.find((m) => m.key === k)?.title || k
const dmy = (d: string) => d.split('-').reverse().join('.')

onMounted(async () => { try { st.value = await adminApi<State>('/admin/modules') } catch (e) { err.value = (e as Error).message } })

async function run(id: string, fn: () => Promise<State>, done = '') {
  busy.value = id; err.value = ''; ok.value = ''
  try { st.value = await fn(); ok.value = done; await info.load(true) } catch (e) { err.value = (e as Error).message } finally { busy.value = '' }
}
const toggle = (m: Mod) => run(m.key, () => adminApi<State>(`/admin/modules/${m.key}`, { method: 'PUT', body: { on: !m.on } }))
const addKey = () => run('key', async () => {
  const r = await adminApi<State>('/admin/modules/license', { method: 'POST', body: { key: key.value } })
  key.value = ''
  return r
}, 'Ключ принят')
const delKey = (l: Lic) => confirm(`Удалить ключ «${l.to}»? Модули из него выключатся.`)
  && run('del' + l.id, () => adminApi<State>(`/admin/modules/license/${l.id}`, { method: 'DELETE' }))
async function copyId() {
  if (!st.value?.install_id) return
  await navigator.clipboard?.writeText(st.value.install_id).catch(() => {})
  copied.value = true; setTimeout(() => (copied.value = false), 1500)
}
</script>

<template>
  <div v-if="st" class="grid gap-4">
    <section class="card divide-y divide-wine-50 dark:divide-night-line">
      <label v-for="m in st.items" :key="m.key" class="flex items-center gap-4 p-5" :class="m.licensed ? 'cursor-pointer' : ''">
        <span class="min-w-0 flex-1">
          <span class="flex flex-wrap items-center gap-2 font-semibold">{{ m.title }}
            <span v-if="m.paid && !m.licensed" class="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">по ключу</span>
            <span v-else-if="m.paid" class="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300">{{ m.until ? `ключ до ${dmy(m.until)}` : 'ключ бессрочный' }}</span>
          </span>
          <span class="mt-0.5 block text-sm muted">{{ m.text }}</span>
        </span>
        <button role="switch" :aria-checked="m.on" :disabled="busy === m.key || !m.licensed" class="relative h-7 w-12 shrink-0 rounded-full transition disabled:opacity-50"
          :class="m.on ? 'bg-wine-700' : 'bg-stone-300 dark:bg-stone-700'" @click.prevent="toggle(m)">
          <span class="absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition-all" :class="m.on ? 'left-[22px]' : 'left-0.5'" />
        </button>
      </label>
    </section>

    <section v-if="hasPaid" class="card p-5">
      <p class="font-semibold">Ключи модулей</p>
      <p class="mt-1 text-sm muted">Платные модули включаются ключом. Чтобы его получить, сообщите поставщику системы ID этой установки.</p>
      <button type="button" class="mt-3 inline-flex h-10 items-center gap-2 rounded-xl bg-wine-50 px-3 font-mono text-sm font-semibold dark:bg-night-line" @click="copyId">
        ID установки: {{ st.install_id }}<Icon v-if="copied" name="check" :size="15" class="text-emerald-600" />
      </button>
      <ul v-if="st.licenses.length" class="mt-4 divide-y divide-wine-50 rounded-2xl border border-wine-50 dark:divide-night-line dark:border-night-line">
        <li v-for="l in st.licenses" :key="l.id" class="flex items-center gap-3 px-4 py-3 text-sm">
          <span class="min-w-0 flex-1"><b>{{ l.to }}</b><span class="block muted">{{ l.modules.map(titleOf).join(', ') }} · {{ l.exp ? `до ${dmy(l.exp)}` : 'бессрочно' }}</span></span>
          <button type="button" class="text-sm font-semibold text-wine-700 hover:underline dark:text-wine-300" :disabled="busy === 'del' + l.id" @click="delKey(l)">Удалить</button>
        </li>
      </ul>
      <form class="mt-4 flex flex-col gap-2 sm:flex-row" @submit.prevent="addKey">
        <input v-model="key" class="input h-11 flex-1 font-mono text-sm" placeholder="PB1.…" autocomplete="off" spellcheck="false" />
        <button class="btn-primary h-11 px-5" :disabled="!key.trim() || busy === 'key'">Ввести ключ</button>
      </form>
    </section>
    <p v-if="ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ ok }}</p>
    <p v-if="err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
  </div>
  <p v-else-if="err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
</template>
