<script setup lang="ts">
// Настройка почты (только разработчик): встроенный сервер или внешний SMTP (reg.ru, Яндекс, Mail.ru, Gmail).
// Пароль хранится зашифрованным и никогда не возвращается сервером — поле пустое = «оставить прежний».
import { computed, onMounted, reactive, ref } from 'vue'
import { adminApi } from '@/api/admin'
import Icon from '@/components/Icon.vue'

interface Preset { id: string; label: string; host: string; port: number; security: 'ssl' | 'starttls' | 'none' }
interface Smtp {
  mode: 'builtin' | 'external'; host: string; port: number; security: 'ssl' | 'starttls' | 'none'; user: string; has_password: boolean
  from_name: string; from_email: string
  active: { host: string | null; port: number; from: string; security: string; source: 'admin' | 'server' }
  presets: Preset[]; can_store: boolean
}
const emit = defineEmits<{ changed: [] }>()
const data = ref<Smtp | null>(null)
const f = reactive({ mode: 'builtin' as Smtp['mode'], host: '', port: 465, security: 'ssl' as Smtp['security'], user: '', password: '', from_name: '', from_email: '' })
const testTo = ref('')
const busy = ref('')
const ok = ref('')
const err = ref('')
const showPass = ref(false)

function fill(d: Smtp) {
  data.value = d
  Object.assign(f, { mode: d.mode, host: d.host, port: d.port, security: d.security, user: d.user, password: '', from_name: d.from_name, from_email: d.from_email })
}
onMounted(async () => { try { fill(await adminApi<Smtp>('/admin/dev/smtp')) } catch (e) { err.value = (e as Error).message } })

async function run(key: string, fn: () => Promise<string | void>) {
  busy.value = key; ok.value = ''; err.value = ''
  try { const m = await fn(); if (m) ok.value = m } catch (e) { err.value = (e as Error).message } finally { busy.value = '' }
}
function usePreset(p: Preset) {
  Object.assign(f, { host: p.host, port: p.port, security: p.security })
  // Для почты на хостинге отправитель обычно совпадает с логином
  if (!f.from_email && f.user.includes('@')) f.from_email = f.user
}
// Порт по умолчанию следует за типом шифрования, если его не меняли вручную
function setSecurity(s: Smtp['security']) {
  const std: Record<string, number> = { ssl: 465, starttls: 587, none: 25 }
  if (Object.values(std).includes(f.port)) f.port = std[s]
  f.security = s
}
const save = () => run('save', async () => {
  fill(await adminApi<Smtp>('/admin/dev/smtp', { method: 'PUT', body: {
    mode: f.mode, host: f.host.trim(), port: f.port, security: f.security, user: f.user.trim(),
    password: f.password ? f.password : null, from_name: f.from_name.trim(), from_email: f.from_email.trim() || null,
  } }))
  emit('changed')
  return f.mode === 'external' ? 'Сохранено. Проверьте подключение и отправьте тестовое письмо.' : 'Сохранено: письма уходят через встроенный сервер'
})
const check = () => run('check', async () => {
  const r = await adminApi<{ host: string; login: boolean }>('/admin/dev/smtp/check', { method: 'POST' })
  return `Подключение к ${r.host} работает${r.login ? ', логин и пароль подошли' : ''}`
})
const test = () => run('test', async () => {
  const r = await adminApi<{ to: string }>('/admin/dev/smtp/test', { method: 'POST', body: { to: testTo.value.trim() || null } })
  return `Письмо отправлено на ${r.to}. Нет во «Входящих» — проверьте «Спам».`
})
const dirty = computed(() => !!data.value && (f.mode !== data.value.mode || f.host !== data.value.host || f.port !== data.value.port
  || f.security !== data.value.security || f.user !== data.value.user || !!f.password || f.from_name !== data.value.from_name || f.from_email !== data.value.from_email))
</script>

<template>
  <section class="card p-5">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <p class="text-lg font-semibold">Почта (SMTP)</p>
        <p class="mt-1 text-sm muted">Подтверждение email, восстановление пароля, уведомления об одобрении и заказах.</p>
      </div>
      <span v-if="data" class="rounded-full px-3 py-1 text-xs font-semibold"
        :class="data.active.host ? 'bg-emerald-50 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-200' : 'bg-amber-50 text-amber-900 dark:bg-amber-900/30 dark:text-amber-100'">
        {{ data.active.host ? `Сейчас: ${data.active.host}:${data.active.port}` : 'Почта выключена' }}
      </span>
    </div>

    <template v-if="data">
      <div class="mt-4 grid gap-2 sm:grid-cols-2">
        <label v-for="m in ([['builtin', 'Встроенный сервер', 'Без настроек. Без PTR-записи у провайдера письма часто попадают в «Спам».'], ['external', 'Почтовый ящик (рекомендуется)', 'Отправка через ящик домена — reg.ru, Яндекс 360, Mail.ru. Письма доходят во «Входящие».']] as const)" :key="m[0]"
          class="cursor-pointer rounded-2xl border-2 p-4 transition" :class="f.mode === m[0] ? 'border-wine-600 bg-wine-50/60 dark:bg-night-line' : 'border-wine-100 dark:border-night-line'">
          <input v-model="f.mode" type="radio" :value="m[0]" class="sr-only" />
          <span class="flex items-center gap-2 text-sm font-semibold"><span class="grid h-4 w-4 place-items-center rounded-full border-2" :class="f.mode === m[0] ? 'border-wine-700' : 'border-wine-200'"><span v-if="f.mode === m[0]" class="h-2 w-2 rounded-full bg-wine-700" /></span>{{ m[1] }}</span>
          <span class="mt-1 block text-xs muted">{{ m[2] }}</span>
        </label>
      </div>

      <form v-if="f.mode === 'external'" class="mt-5 space-y-4" @submit.prevent="save">
        <div>
          <p class="mb-1.5 text-xs font-medium muted">Быстрая настройка</p>
          <div class="flex flex-wrap gap-2">
            <button v-for="p in data.presets" :key="p.id" type="button" class="chip h-8 text-xs" :class="f.host === p.host ? 'chip-active' : ''" @click="usePreset(p)">{{ p.label }}</button>
          </div>
        </div>
        <div class="grid gap-3 sm:grid-cols-[minmax(0,1fr)_110px_170px]">
          <label><span class="mb-1 block text-xs font-medium muted">Сервер</span><input v-model="f.host" class="input h-11 font-mono text-sm" placeholder="mail.hosting.reg.ru" required /></label>
          <label><span class="mb-1 block text-xs font-medium muted">Порт</span><input v-model.number="f.port" type="number" min="1" max="65535" class="input h-11 tabular-nums" required /></label>
          <label><span class="mb-1 block text-xs font-medium muted">Шифрование</span>
            <select :value="f.security" class="input h-11" @change="setSecurity(($event.target as HTMLSelectElement).value as Smtp['security'])">
              <option value="ssl">SSL/TLS (465)</option><option value="starttls">STARTTLS (587)</option><option value="none">Без шифрования</option>
            </select></label>
        </div>
        <div class="grid gap-3 sm:grid-cols-2">
          <label><span class="mb-1 block text-xs font-medium muted">Логин (обычно адрес ящика)</span><input v-model="f.user" class="input h-11" autocomplete="off" placeholder="price@your-company.ru" /></label>
          <label><span class="mb-1 block text-xs font-medium muted">Пароль ящика</span>
            <span class="relative block">
              <input v-model="f.password" :type="showPass ? 'text' : 'password'" class="input h-11 pr-20" autocomplete="new-password"
                :placeholder="data.has_password ? '•••••••• сохранён — оставьте пустым' : 'Пароль или пароль приложения'" :disabled="!data.can_store" />
              <button type="button" class="absolute right-2 top-1/2 -translate-y-1/2 rounded-xl px-2 py-1 text-xs font-semibold muted" @click="showPass = !showPass">{{ showPass ? 'Скрыть' : 'Показать' }}</button>
            </span>
            <span v-if="!data.can_store" class="mt-1 block text-xs text-amber-700 dark:text-amber-300">На сервере не задан ключ шифрования — пароль сохранить нельзя.</span>
          </label>
        </div>
        <div class="grid gap-3 sm:grid-cols-2">
          <label><span class="mb-1 block text-xs font-medium muted">Имя отправителя</span><input v-model="f.from_name" class="input h-11" maxlength="120" /></label>
          <label><span class="mb-1 block text-xs font-medium muted">Адрес отправителя</span><input v-model="f.from_email" type="email" class="input h-11" placeholder="как логин" /></label>
        </div>
        <p class="rounded-2xl bg-wine-50/60 p-3 text-xs dark:bg-night-line">Для Яндекса и Gmail нужен «пароль приложения» из настроек безопасности.</p>
      </form>

      <div class="mt-5 flex flex-wrap gap-2">
        <button class="btn-primary h-10 text-sm" :disabled="!!busy || !dirty" @click="save"><Icon name="check" :size="16" />{{ busy === 'save' ? 'Сохраняем…' : 'Сохранить' }}</button>
        <button class="btn-ghost h-10 text-sm" :disabled="!!busy || dirty || !data.active.host" @click="check"><Icon name="refresh" :size="16" />Проверить подключение</button>
      </div>
      <div class="mt-4 flex flex-wrap items-center gap-2 rounded-2xl border border-wine-100 p-3 dark:border-night-line">
        <input v-model="testTo" type="email" class="input h-10 min-w-0 flex-1 text-sm" placeholder="Куда отправить тест (по умолчанию — вам)" />
        <button class="btn-ghost h-10 text-sm" :disabled="!!busy || dirty || !data.active.host" @click="test"><Icon name="mail" :size="16" />{{ busy === 'test' ? 'Отправляем…' : 'Тестовое письмо' }}</button>
      </div>
      <p v-if="dirty" class="mt-2 text-xs muted">Сначала сохраните изменения — проверка идёт по сохранённым настройкам.</p>
    </template>
    <p v-if="err" class="mt-3 text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
    <p v-if="ok" class="mt-3 text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ ok }}</p>
  </section>
</template>
