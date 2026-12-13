<script setup lang="ts">
// Профиль → «Способы входа»: что привязано к аккаунту, подключение новых, пароль к почте, доп. контакты.
import { computed, onMounted, ref } from 'vue'
import { api } from '@/api/client'
import type { Contact, Identity } from '@/api/types'
import { useAuth } from '@/stores/auth'
import { useCart } from '@/stores/cart'
import Icon from '@/components/Icon.vue'
import BrandMark from './BrandMark.vue'
import BotWait from './BotWait.vue'

const auth = useAuth()
const items = ref<Identity[]>([])
const contacts = ref<Contact[]>([])
const bot = ref<'telegram' | 'max' | null>(null)
const emailForm = ref(false)
const email = ref('')
const sentTo = ref('')
const pwForm = ref(false)
const pw = ref({ password: '', current: '' })
const busy = ref(false)
const error = ref('')
const notice = ref('')
const SOURCE: Record<string, string> = { vk: 'из VK', telegram: 'из Telegram', max: 'из MAX', merge: 'из объединённого аккаунта', email: 'почта' }

async function load() {
  const r = await api<{ items: Identity[]; contacts: Contact[] }>('/me/identities')
  items.value = r.items
  contacts.value = r.contacts
}
const has = (p: string) => items.value.some((i) => i.provider === p)
const emailIdent = computed(() => items.value.find((i) => i.provider === 'email' && i.verified))
const canAdd = computed(() => {
  const p = auth.providers
  if (!p) return []
  const out: { k: 'telegram' | 'max' | 'vk' | 'email'; l: string }[] = []
  if (p.telegram && !has('telegram')) out.push({ k: 'telegram', l: 'Telegram' })
  if (p.max && !has('max')) out.push({ k: 'max', l: 'MAX' })
  if (p.vk && !has('vk')) out.push({ k: 'vk', l: 'VK ID' })
  if (p.email && p.password_reset) out.push({ k: 'email', l: has('email') ? 'Ещё почту' : 'Почту' })
  return out
})

async function run(fn: () => Promise<unknown>, ok?: string) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await fn(); if (ok) notice.value = ok } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
function add(k: 'telegram' | 'max' | 'vk' | 'email') {
  error.value = ''; notice.value = ''
  if (k === 'telegram' || k === 'max') bot.value = k
  else if (k === 'vk') run(() => auth.startVk(true, '/profile'))
  else { emailForm.value = true; sentTo.value = '' }
}
async function linked(status: string) {
  bot.value = null
  await load()
  await auth.refresh()
  useCart().pull() // при объединении аккаунтов корзины сложились на сервере
  notice.value = status === 'linked' ? 'Способ входа привязан' : ''
}
const sendBind = () => run(async () => {
  const r = await api<{ email: string }>('/me/email', { method: 'POST', body: { email: email.value } })
  sentTo.value = r.email
  email.value = ''
})
const unlink = (i: Identity) => {
  if (!confirm(`Отвязать ${i.provider_label} (${i.label})? Войти этим способом будет нельзя.`)) return
  run(async () => { await api(`/me/identities/${i.id}`, { method: 'DELETE' }); await load(); await auth.refresh() }, 'Отвязано')
}
const savePw = () => run(async () => {
  await api('/me/password', { method: 'POST', body: { password: pw.value.password, current_password: pw.value.current || null } })
  pw.value = { password: '', current: '' }
  pwForm.value = false
  await load()
}, 'Пароль сохранён')

onMounted(async () => { await auth.loadProviders().catch(() => null); await load().catch(() => null) })
</script>

<template>
  <section class="card mt-4 p-5">
    <p class="text-sm font-semibold">Способы входа</p>
    <p class="mt-0.5 text-xs muted">Любым из них вы попадёте в этот же аккаунт — с заказами и корзиной.</p>

    <ul class="mt-3 divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="i in items" :key="i.id" class="flex items-center gap-3 py-2.5">
        <BrandMark :name="i.provider" :size="32" />
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold">{{ i.provider_label }}</p>
          <p class="truncate text-xs muted">{{ i.label }}<template v-if="i.provider === 'email'"> · {{ i.verified ? (i.password ? 'есть пароль' : 'вход по ссылке') : 'не подтверждена' }}</template></p>
        </div>
        <button v-if="items.length > 1" class="text-xs font-semibold muted hover:text-wine-700" :disabled="busy" @click="unlink(i)">Отвязать</button>
      </li>
    </ul>

    <BotWait v-if="bot" class="mt-3" :provider="bot" link @done="linked" @cancel="bot = null" />

    <div v-else-if="emailForm" class="mt-3 rounded-2xl bg-wine-50/60 p-4 dark:bg-night-line/60">
      <template v-if="sentTo">
        <p class="text-sm">Письмо со ссылкой отправлено на <b>{{ sentTo }}</b>. Откройте его — почта привяжется к аккаунту.</p>
        <button class="btn-ghost mt-3 h-10 w-full" @click="emailForm = false">Готово</button>
      </template>
      <form v-else class="space-y-2" @submit.prevent="sendBind">
        <p class="text-sm muted">Основная почта аккаунта не изменится — новая станет ещё одним способом входа.</p>
        <input v-model="email" class="input" type="email" placeholder="Почта" autocomplete="email" required />
        <div class="flex gap-2">
          <button type="button" class="btn-ghost h-10 flex-1" @click="emailForm = false">Отмена</button>
          <button class="btn-primary h-10 flex-1" :disabled="busy">Прислать ссылку</button>
        </div>
      </form>
    </div>

    <div v-else-if="canAdd.length" class="mt-3">
      <p class="mb-2 text-xs muted">Подключить:</p>
      <div class="flex flex-wrap gap-2">
        <button v-for="a in canAdd" :key="a.k" class="chip h-10 gap-2 pl-1.5" :disabled="busy" @click="add(a.k)">
          <BrandMark :name="a.k" :size="26" />{{ a.l }}
        </button>
      </div>
    </div>

    <div v-if="emailIdent && !bot && !emailForm" class="mt-4 border-t border-wine-50 pt-3 dark:border-night-line">
      <button v-if="!pwForm" class="text-sm font-semibold text-wine-700 dark:text-wine-300" @click="pwForm = true">
        {{ emailIdent.password ? 'Сменить пароль' : 'Задать пароль для входа по почте' }}
      </button>
      <form v-else class="space-y-2" @submit.prevent="savePw">
        <input v-if="emailIdent.password" v-model="pw.current" class="input" type="password" placeholder="Текущий пароль" autocomplete="current-password" required />
        <input v-model="pw.password" class="input" type="password" minlength="8" placeholder="Новый пароль (от 8 символов)" autocomplete="new-password" required />
        <div class="flex gap-2">
          <button type="button" class="btn-ghost h-10 flex-1" @click="pwForm = false">Отмена</button>
          <button class="btn-primary h-10 flex-1" :disabled="busy">Сохранить</button>
        </div>
      </form>
    </div>

    <div v-if="contacts.length" class="mt-4 border-t border-wine-50 pt-3 dark:border-night-line">
      <p class="text-xs font-semibold muted">Дополнительные контакты</p>
      <ul class="mt-1.5 space-y-1 text-sm">
        <li v-for="c in contacts" :key="c.kind + c.value" class="flex items-center gap-2">
          <Icon :name="c.kind === 'email' ? 'mail' : 'phone'" :size="15" class="muted" />
          <span class="truncate">{{ c.value }}</span><span class="text-xs muted">{{ SOURCE[c.source] ?? c.source }}</span>
        </li>
      </ul>
    </div>

    <p v-if="error" class="mt-3 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
    <p v-if="notice" class="mt-3 flex gap-2 text-sm text-emerald-700 dark:text-emerald-400"><Icon name="check" :size="18" class="shrink-0" />{{ notice }}</p>
  </section>
</template>
