<script setup lang="ts">
// Общая страница для ссылок из писем (подтверждение, вход, привязка почты, новый пароль) и возврата из VK ID.
// Сессию получает устройство, где ссылку открыли. Особые случаи (защита «подтвердил один — вошёл другой»):
// — подтверждение почты открыли не там, где регистрировались → вопрос «это вы регистрировались?»;
// — вход по ссылке запрашивали с другого устройства → «войти и там?» по коду сверки с того экрана;
// — привязку почты открыли не в аккаунте, начавшем её → войти в этот аккаунт и открыть ссылку снова;
// — возврат из VK в другом браузере → начать вход заново здесь;
// — «Это не я — завершить все сеансы» из письма о входе.
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import { useAuth, type OtherDevice, type VerifyAsk } from '@/stores/auth'

const props = defineProps<{ kind: 'verify' | 'reset' | 'magic' | 'bind' | 'done' | 'mail' }>()
const route = useRoute()
const router = useRouter()
const auth = useAuth()
const error = ref('')
const busy = ref(false)
const password = ref('')
const ask = ref<VerifyAsk | null>(null)          // подтверждение почты с другого устройства
const other = ref<OtherDevice | null>(null)      // вход по ссылке запрошен на другом устройстве
const otherDone = ref('')
const otherNext = ref('')
const loginAgain = ref(false)                    // привязка почты: нужно войти в аккаунт, начавший её
const vkAgain = ref(false)
const revoke = ref(false)
const info = ref('')
const q = (k: string) => (typeof route.query[k] === 'string' ? (route.query[k] as string) : '')
const safeNext = () => (q('next').startsWith('/') && !q('next').startsWith('//') ? q('next') : '/profile')
const nextOf = (status: string, to?: string) => (status === 'new' ? { path: '/login', query: { next: to ?? safeNext() } } : to ?? safeNext())

async function go(fn: () => Promise<string>, to?: string) {
  busy.value = true; error.value = ''
  try {
    const status = await fn()
    // Новый способ входа — экран выбора «создать / у меня уже есть аккаунт»
    router.replace(nextOf(status, to))
  } catch (e) { fail(e) } finally { busy.value = false }
}
function fail(e: unknown) {
  error.value = (e as Error).message
  const code = e instanceof ApiError ? e.data?.code : ''
  loginAgain.value = code === 'bind_elsewhere'
  vkAgain.value = code === 'other_browser'
}

async function verify(answer?: 'confirm' | 'deny') {
  busy.value = true; error.value = ''
  try {
    const r = await auth.verifyEmail(q('token'), answer)
    if (r === 'denied') { ask.value = null; info.value = 'Регистрация отменена. Никто не сможет войти по этой почте с чужим паролем.'; return }
    if (typeof r === 'object') { ask.value = r; return }
    router.replace(nextOf(r))
  } catch (e) { fail(e) } finally { busy.value = false }
}

async function magic() {
  busy.value = true; error.value = ''
  try {
    const r = await auth.consumeMagic(q('token'))
    if (r.other && r.status === 'ok') { other.value = r.other; otherNext.value = safeNext(); return }
    router.replace(nextOf(r.status))
  } catch (e) { fail(e) } finally { busy.value = false }
}
async function approve(pin: number | null) {
  if (!other.value) return
  busy.value = true; error.value = ''
  try {
    await auth.magicApprove(other.value.k, pin)
    otherDone.value = pin === null ? 'Хорошо, там вход не выполнен.' : 'Готово — на том устройстве вход выполнится через пару секунд.'
  } catch (e) { otherDone.value = (e as Error).message } finally { busy.value = false; other.value = null }
}

async function revokeAll() {
  busy.value = true; error.value = ''
  try {
    const n = await auth.revokeAll(q('revoke'))
    revoke.value = false
    info.value = `Все сеансы завершены (${n}). На своих устройствах войдите заново. Если у аккаунта есть пароль — смените его.`
  } catch (e) { fail(e) } finally { busy.value = false }
}

function relogin() {
  router.replace({ path: '/login', query: { next: route.fullPath } })
}
async function vkRestart() {
  busy.value = true
  try { await auth.startVk(false, safeNext()) } catch (e) { fail(e); busy.value = false }
}

onMounted(() => {
  if (props.kind === 'verify') verify()
  if (props.kind === 'magic') magic()
  if (props.kind === 'bind') go(() => auth.bindEmail(q('token')))
  if (props.kind === 'mail') go(async () => { const st = await auth.enterMail(String(route.params.token)); return st }, '/catalog')
  if (props.kind === 'done') {
    if (q('revoke')) revoke.value = true
    else if (q('error')) error.value = q('error')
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

      <template v-else-if="revoke">
        <h1 class="h-serif text-2xl">Завершить все сеансы?</h1>
        <p class="mt-2 text-sm muted">Вход в аккаунт закроется на всех устройствах — и у того, кто вошёл без вас. Свои устройства потом войдут заново.</p>
        <button class="btn-primary mt-4 w-full" :disabled="busy" @click="revokeAll">Завершить все сеансы</button>
        <RouterLink to="/" class="btn-ghost mt-2 w-full">Это был я — не нужно</RouterLink>
      </template>

      <template v-else-if="ask">
        <h1 class="h-serif text-2xl">Это вы регистрировались?</h1>
        <p class="mt-2 text-sm">Аккаунт с почтой <b>{{ ask.email }}</b> создан на другом устройстве<template v-if="ask.device">: <b>{{ ask.device }}</b></template><template v-if="ask.when">, {{ ask.when }}</template>.</p>
        <p class="mt-2 text-sm muted">Если вы не регистрировались, а ссылку вам прислали с просьбой «подтвердить» — нажмите «Это не я»: регистрация отменится.</p>
        <button class="btn-primary mt-4 w-full" :disabled="busy" @click="verify('confirm')">Да, это я — подтвердить почту</button>
        <button class="btn-ghost mt-2 w-full" :disabled="busy" @click="verify('deny')">Это не я</button>
      </template>

      <template v-else-if="other">
        <h1 class="h-serif text-2xl">Вы вошли на этом устройстве</h1>
        <p class="mt-2 text-sm">Ссылку запрашивали с другого устройства<template v-if="other.device">: <b>{{ other.device }}</b></template><template v-if="other.when">, {{ other.when }}</template>. Войти и там?</p>
        <p class="mt-2 text-sm muted">Нажмите код, который показан на экране того устройства. Если вы не запрашивали вход там или кто-то просит назвать код — нажмите «Не нужно».</p>
        <div class="mt-4 grid grid-cols-3 gap-2">
          <button v-for="n in other.choices" :key="n" class="btn-ghost h-14 text-xl font-semibold" :disabled="busy" @click="approve(n)">{{ n }}</button>
        </div>
        <button class="btn-primary mt-3 w-full" :disabled="busy" @click="approve(null)">Не нужно</button>
      </template>

      <template v-else-if="otherDone || info">
        <p class="text-sm">{{ otherDone || info }}</p>
        <RouterLink :to="otherDone ? otherNext || '/profile' : auth.isAuthed ? '/profile' : '/login'" class="btn-primary mt-4 w-full">{{ otherDone || auth.isAuthed ? 'Продолжить' : 'Ко входу' }}</RouterLink>
      </template>

      <p v-else-if="!error" class="text-center muted">{{ kind === 'bind' ? 'Привязываем почту…' : 'Выполняем вход…' }}</p>

      <template v-if="error">
        <p class="mt-3 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
        <button v-if="loginAgain && !auth.isAuthed" class="btn-primary mt-4 w-full" @click="relogin">Войти и привязать почту</button>
        <button v-else-if="vkAgain" class="btn-primary mt-4 w-full" :disabled="busy" @click="vkRestart">Войти через VK здесь</button>
        <RouterLink :to="auth.isAuthed ? '/profile' : '/login'" class="btn-ghost mt-2 w-full">{{ auth.isAuthed ? 'В профиль' : 'Ко входу' }}</RouterLink>
      </template>
    </div>
  </main>
</template>
