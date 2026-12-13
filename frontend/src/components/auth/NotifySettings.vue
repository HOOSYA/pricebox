<script setup lang="ts">
// Профиль → «Уведомления»: что присылать в Telegram и MAX (по каждому мессенджеру отдельно)
import { onMounted, ref } from 'vue'
import { api } from '@/api/client'

interface Channel { provider: 'telegram' | 'max'; label: string; connected: boolean; events: Record<string, boolean> }
interface Notify { events: Record<string, string>; channels: Channel[] }

const data = ref<Notify | null>(null)
const busy = ref('')
const err = ref('')

onMounted(async () => {
  try { data.value = await api<Notify>('/me/notify') } catch { /* блок просто не покажется */ }
})

async function toggle(ch: Channel, event: string, on: boolean) {
  busy.value = ch.provider + event; err.value = ''
  try {
    data.value = await api<Notify>('/me/notify', { method: 'PUT', body: { provider: ch.provider, event, on } })
  } catch (e) {
    err.value = (e as Error).message
    ch.events[event] = !on
  } finally { busy.value = '' }
}
</script>

<template>
  <section v-if="data && data.channels.length" class="card mt-4 p-5">
    <p class="text-sm font-semibold">Уведомления</p>
    <p class="text-xs muted">Что присылать вам в мессенджеры</p>
    <div v-for="ch in data.channels" :key="ch.provider" class="mt-4 border-t border-wine-50 pt-3 first-of-type:border-0 dark:border-night-line">
      <p class="text-sm font-medium">{{ ch.label }}</p>
      <ul v-if="ch.connected" class="mt-1">
        <li v-for="(label, k) in data.events" :key="k">
          <label class="flex cursor-pointer items-center justify-between gap-3 py-2 text-sm">
            <span class="min-w-0">{{ label }}</span>
            <input type="checkbox" class="toggle shrink-0" :checked="ch.events[k]" :disabled="busy === ch.provider + k"
              @change="toggle(ch, String(k), ($event.target as HTMLInputElement).checked)" />
          </label>
        </li>
      </ul>
      <p v-else class="mt-1 text-xs muted">Не подключён — подключите {{ ch.label }} в «Способах входа» выше, чтобы получать уведомления.</p>
    </div>
    <p v-if="err" class="mt-2 text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>
  </section>
</template>
