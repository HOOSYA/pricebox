<script setup lang="ts">
// Вход в управление. Три пути:
//  1) кнопка «Админка» в Telegram-боте сотрудников — вход автоматически (initData проверяет сервер);
//  2) «Войти через Telegram» на компьютере — сверка кода в боте сотрудников; на новом устройстве бот присылает
//     кнопку «Открыть управление» (?h=…), и вход происходит там, где её нажали (защита от подсунутой ссылки);
//  3) тем же аккаунтом, что и на сайте (Telegram/VK/email), если у него есть роль сотрудника.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError, tokens } from '@/api/client'
import { switchToAdmin } from '@/api/admin'
import { useAuth } from '@/stores/auth'
import { openLink, tg, waitForTelegram } from '@/composables/telegram'
import Icon from '@/components/Icon.vue'
import BrandLogo from '@/components/BrandLogo.vue'
import { useInfo } from '@/stores/info'

const info = useInfo()

const router = useRouter()
const route = useRoute()
const auth = useAuth()
const checking = ref(true)
const noAccess = ref(false)
const err = ref('')
const waiting = ref(false)
const pin = ref<number | null>(null)
const elsewhere = ref(false)
let timer: number | undefined

const next = () => {
  const n = String(route.query.next || '')
  return n.startsWith('/admin') && !n.startsWith('/admin/login') ? n : '/admin'
}
const enter = (token: string) => { tokens.staff = token; router.replace(next()) }

onMounted(async () => {
  const h = typeof route.query.h === 'string' ? route.query.h : ''
  if (h) { // кнопка «Открыть управление» из бота
    router.replace({ query: { ...route.query, h: undefined } })
    try { return enter((await api<{ token: string }>('/admin/auth/tg-handoff', { method: 'POST', body: { token: h } })).token) } catch (e) {
      err.value = (e as Error).message
    }
  }
  if (tokens.staff) return router.replace(next())
  await waitForTelegram()
  const w = tg()
  if (w) { // открыто кнопкой «Админка» в боте сотрудников
    try { return enter((await api<{ token: string }>('/admin/auth/telegram', { method: 'POST', body: { init_data: w.initData } })).token) } catch (e) {
      if (e instanceof ApiError && e.status === 403) err.value = e.message
    }
  }
  if (!auth.ready) await auth.init()
  if (tokens.customer) {
    if (await switchToAdmin()) return router.replace(next())
    noAccess.value = !!auth.customer
  }
  checking.value = false
})
onBeforeUnmount(() => clearInterval(timer))

async function viaBot() {
  err.value = ''; elsewhere.value = false
  try {
    const r = await api<{ url: string; code: string; ttl: number; pin?: number }>('/admin/auth/tg-login', { method: 'POST' })
    openLink(r.url)
    pin.value = r.pin ?? null
    waiting.value = true
    const until = Date.now() + r.ttl * 1000
    clearInterval(timer)
    timer = window.setInterval(async () => {
      if (Date.now() > until) { clearInterval(timer); waiting.value = false; err.value = 'Время вышло — попробуйте ещё раз'; return }
      try {
        const p = await api<{ pending?: boolean; token?: string; elsewhere?: boolean }>(`/admin/auth/tg-login/${r.code}`, { method: 'POST' })
        if (p.token) { clearInterval(timer); enter(p.token) }
        else if (p.elsewhere) { clearInterval(timer); waiting.value = false; elsewhere.value = true }
      } catch (e) { clearInterval(timer); waiting.value = false; err.value = (e as Error).message }
    }, 2000)
  } catch (e) { err.value = (e as Error).message }
}
function siteLogin() { router.push({ path: '/login', query: { next: next() } }) }
</script>

<template>
  <main class="grid min-h-[100dvh] place-items-center px-4">
    <p v-if="checking" class="text-sm muted">Проверяем доступ…</p>
    <div v-else class="card w-full max-w-sm p-7">
      <BrandLogo :size="44" />
      <h1 class="h-serif pt-3 text-2xl">Кабинет менеджера</h1>
      <p class="mt-1 text-sm muted">{{ info.info?.brand?.short }}</p>

      <p v-if="noAccess" class="mt-4 rounded-2xl bg-amber-50 p-3 text-sm dark:bg-amber-900/20">
        Вы вошли на сайт как <b>{{ auth.customer?.name || 'клиент' }}</b>, но у этого аккаунта нет доступа к управлению.
        Попросите старшего менеджера выдать доступ или войдите через Telegram-бота сотрудников.
      </p>

      <button class="btn-primary mt-5 w-full" :disabled="waiting" @click="viaBot"><Icon name="send" :size="18" />{{ waiting ? 'Подтвердите вход в боте…' : 'Войти через Telegram' }}</button>
      <div v-if="waiting" class="mt-3 text-center">
        <template v-if="pin">
          <p class="text-xs muted">Нажмите в боте код</p>
          <p class="font-mono text-4xl font-bold tracking-widest text-wine-700 dark:text-wine-200" aria-live="polite">{{ pin }}</p>
        </template>
        <p class="mt-1 text-xs muted">Откроется бот сотрудников — нажмите «Старт», затем этот код. Никому его не называйте.
          <button class="font-semibold text-wine-700 dark:text-wine-300" @click="viaBot">Открыть ещё раз</button></p>
      </div>
      <p v-if="elsewhere" class="mt-3 rounded-2xl bg-amber-50 p-3 text-sm dark:bg-amber-900/20">
        Код верный. С этого устройства вы ещё не входили, поэтому вход — по кнопке <b>«Открыть управление»</b> в сообщении
        бота: откройте её на устройстве, где хотите работать. Если у вас Telegram на этом компьютере — нажмите её там.
      </p>
      <button v-if="noAccess" class="btn-ghost mt-2 w-full" @click="auth.logout(); noAccess = false">Выйти из аккаунта сайта</button>
      <button v-else class="btn-ghost mt-2 w-full" @click="siteLogin"><Icon name="user" :size="18" />Аккаунтом сайта</button>
      <p v-if="err" class="mt-3 text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>

      <RouterLink to="/" class="mt-4 block text-center text-sm font-semibold text-wine-700 dark:text-wine-300">На сайт</RouterLink>
    </div>
  </main>
</template>
