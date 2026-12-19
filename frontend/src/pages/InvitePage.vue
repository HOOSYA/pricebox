<script setup lang="ts">
// Приглашение в команду: войти своим аккаунтом сайта → принять → сразу в управление.
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import { switchToAdmin } from '@/api/admin'
import { useAuth } from '@/stores/auth'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuth()
const token = String(route.params.token)
const info = ref<{ role: 'developer' | 'owner' | 'admin' | 'manager' | 'purchasing' | 'storekeeper'; role_label: string; shop: string } | null>(null)
const AS = { developer: 'разработчика', owner: 'владельца', admin: 'старшего менеджера', manager: 'менеджера', purchasing: 'сотрудника закупки', storekeeper: 'кладовщика' }
const error = ref('')
const busy = ref(false)
onMounted(async () => {
  if (!auth.ready) await auth.init()
  try { info.value = await api(`/staff-invite/${token}`) } catch (e) { error.value = (e as Error).message }
})
const login = () => router.push({ path: '/login', query: { next: route.fullPath } })
async function accept() {
  busy.value = true; error.value = ''
  try {
    await api(`/staff-invite/${token}/accept`, { method: 'POST' })
    await auth.init()
    if (await switchToAdmin()) router.replace('/admin')
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <main class="pt-safe pb-nav grid min-h-[80dvh] place-items-center px-4">
    <div class="card w-full max-w-sm p-7 text-center">
      <span class="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-wine-700 text-white"><Icon name="users" /></span>
      <template v-if="info">
        <h1 class="h-serif mt-4 text-2xl">Приглашение в команду</h1>
        <p class="mt-2 text-sm muted">«{{ info.shop }}» приглашает вас как <b class="text-wine-800 dark:text-wine-100">{{ AS[info.role] }}</b>.</p>
        <template v-if="auth.customer">
          <p class="mt-4 text-sm">Вы вошли как <b>{{ auth.customer.name || auth.customer.email || 'клиент' }}</b></p>
          <button class="btn-primary mt-4 w-full" :disabled="busy" @click="accept">Принять и открыть управление</button>
          <button class="mt-3 text-sm font-medium muted hover:text-wine-700" @click="auth.logout()">Это не я — войти другим аккаунтом</button>
        </template>
        <template v-else>
          <p class="mt-4 text-sm muted">Войдите через Telegram, VK или email — этим же аккаунтом вы будете заходить в управление.</p>
          <button class="btn-primary mt-4 w-full" @click="login">Войти</button>
        </template>
      </template>
      <p v-if="error" class="mt-4 rounded-2xl bg-wine-50 p-3 text-sm text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>
    </div>
  </main>
</template>
