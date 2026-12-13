<script setup lang="ts">
// Общая страница для ссылок из писем (подтверждение, вход, привязка почты, новый пароль) и возврата из VK ID
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '@/stores/auth'

const props = defineProps<{ kind: 'verify' | 'reset' | 'magic' | 'bind' | 'done' | 'mail' }>()
const route = useRoute()
const router = useRouter()
const auth = useAuth()
const error = ref('')
const busy = ref(false)
const password = ref('')
const q = (k: string) => (typeof route.query[k] === 'string' ? (route.query[k] as string) : '')
const safeNext = () => (q('next').startsWith('/') && !q('next').startsWith('//') ? q('next') : '/profile')

async function go(fn: () => Promise<string>, to?: string) {
  busy.value = true; error.value = ''
  try {
    const status = await fn()
    // Новый способ входа — экран выбора «создать / у меня уже есть аккаунт»
    router.replace(status === 'new' ? { path: '/login', query: { next: to ?? safeNext() } } : to ?? safeNext())
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
onMounted(() => {
  if (props.kind === 'verify') go(() => auth.verifyEmail(q('token')))
  if (props.kind === 'magic') go(() => auth.consumeMagic(q('token')))
  if (props.kind === 'bind') go(() => auth.bindEmail(q('token')))
  if (props.kind === 'mail') go(async () => { const st = await auth.enterMail(String(route.params.token)); return st }, '/catalog')
  if (props.kind === 'done') {
    if (q('error')) error.value = q('error')
    else go(() => auth.done(q('c')))
  }
})
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-md px-4 pt-12">
    <div class="card p-5">
      <template v-if="kind === 'reset'">
        <h1 class="h-serif text-2xl">Новый пароль</h1>
        <form class="mt-4 space-y-3" @submit.prevent="go(() => auth.reset(q('token'), password))">
          <input v-model="password" class="input" type="password" minlength="8" placeholder="Новый пароль (от 8 символов)" autocomplete="new-password" required />
          <button class="btn-primary w-full" :disabled="busy">Сохранить и войти</button>
        </form>
      </template>
      <p v-else-if="!error" class="text-center muted">{{ kind === 'bind' ? 'Привязываем почту…' : 'Выполняем вход…' }}</p>
      <p v-if="error" class="mt-3 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
      <RouterLink v-if="error" :to="auth.isAuthed ? '/profile' : '/login'" class="btn-ghost mt-4 w-full">{{ auth.isAuthed ? 'В профиль' : 'Ко входу' }}</RouterLink>
    </div>
  </main>
</template>
