<script setup lang="ts">
// Приглашение в ИП: ссылка /org-invite#<токен>. Токен во фрагменте — он не уходит на сервер в адресе страницы
// (логи, Referer); сайт передаёт его в теле запроса. До входа токен держим в sessionStorage этой вкладки.
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import { useAuth } from '@/stores/auth'
import type { OrgPoint } from '@/api/types'
import Icon from '@/components/Icon.vue'

const KEY = 'org-invite'
const router = useRouter()
const auth = useAuth()
const token = ref('')
const info = ref<{ org: string; owner: string; label: string; all_points: boolean; points: OrgPoint[]; already_member: boolean } | null>(null)
const error = ref('')
const busy = ref(false)
onMounted(async () => {
  const h = location.hash.replace(/^#/, '')
  if (h) {
    sessionStorage.setItem(KEY, h)
    history.replaceState(null, '', location.pathname)  // токен не остаётся в адресной строке и истории
  }
  token.value = h || sessionStorage.getItem(KEY) || ''
  if (!auth.ready) await auth.init()
  if (!token.value) { error.value = 'Ссылка неполная — попросите владельца ИП прислать её ещё раз'; return }
  try { info.value = await api('/org-invite/preview', { method: 'POST', body: { token: token.value } }) } catch (e) { error.value = (e as Error).message }
})
const login = () => router.push({ path: '/login', query: { next: '/org-invite' } })
async function accept() {
  busy.value = true; error.value = ''
  try {
    await api('/org-invite/accept', { method: 'POST', body: { token: token.value } })
    sessionStorage.removeItem(KEY)
    await auth.refresh()
    router.replace('/profile')
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <main class="pt-safe pb-nav grid min-h-[80dvh] place-items-center px-4">
    <div class="card w-full max-w-sm p-7 text-center">
      <span class="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-wine-700 text-white"><Icon name="users" /></span>
      <template v-if="info">
        <h1 class="h-serif mt-4 text-2xl">Приглашение в «{{ info.org }}»</h1>
        <p class="mt-2 text-sm muted">{{ info.owner }} приглашает вас заказывать и вести переписку по
          <b class="text-wine-800 dark:text-wine-100">{{ info.all_points ? 'всем адресам организации' : info.points.length === 1 ? 'адресу' : 'адресам' }}</b>:</p>
        <ul v-if="!info.all_points" class="mt-2 space-y-1 text-sm">
          <li v-for="p in info.points" :key="p.id"><b>{{ p.title || p.address }}</b><span v-if="p.title" class="muted"> · {{ p.address }}</span></li>
        </ul>
        <template v-if="auth.customer">
          <p class="mt-4 text-sm">Вы вошли как <b>{{ auth.customer.name || auth.customer.email || 'клиент' }}</b></p>
          <p v-if="info.already_member" class="mt-2 text-sm text-amber-800 dark:text-amber-200">Этот аккаунт уже состоит в организации — сначала выйдите из неё в профиле.</p>
          <button class="btn-primary mt-4 w-full" :disabled="busy || info.already_member" @click="accept">Принять приглашение</button>
          <button class="mt-3 text-sm font-medium muted hover:text-wine-700" @click="auth.logout()">Это не я — войти другим аккаунтом</button>
        </template>
        <template v-else>
          <p class="mt-4 text-sm muted">Войдите или зарегистрируйтесь — через Telegram, VK, MAX или email.</p>
          <button class="btn-primary mt-4 w-full" @click="login">Войти</button>
        </template>
      </template>
      <p v-if="error" class="mt-4 rounded-2xl bg-wine-50 p-3 text-sm text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>
    </div>
  </main>
</template>
