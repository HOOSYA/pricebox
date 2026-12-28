<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuth } from '@/stores/auth'
import Icon from '@/components/Icon.vue'
import BrandMark from '@/components/auth/BrandMark.vue'
import LoginMethods from '@/components/auth/LoginMethods.vue'

const auth = useAuth()
const route = useRoute()
const router = useRouter()
const next = computed(() => (typeof route.query.next === 'string' && route.query.next.startsWith('/') && !route.query.next.startsWith('//') ? route.query.next : '/profile'))
/** Экран первого входа: «Создать аккаунт» или «У меня уже есть аккаунт» */
const haveAccount = ref(false)
const busy = ref(false)
const error = ref('')
/** Адрес, на который ушло письмо подтверждения (экран «Проверьте почту») */
const verifyEmail = ref('')
const resent = ref(false)

function done(status: string) {
  if (status === 'new') { haveAccount.value = false; return } // способ входа новый — покажем выбор
  router.replace(next.value)
}
async function create() {
  busy.value = true; error.value = ''
  try { await auth.createFromTicket(); router.replace(next.value) } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
function forget() { auth.setTicket(null); haveAccount.value = false; error.value = '' }
async function resend() {
  busy.value = true; error.value = ''
  try { await auth.resendVerify(verifyEmail.value); resent.value = true } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}

/** Кнопка «Войти на этом устройстве» из бота (?bh=…): аккаунт сотрудника или объединение аккаунтов —
 *  вход выполняется там, где кнопку нажал владелец Telegram/MAX, а не на устройстве, начавшем вход */
const handoff = ref<'' | 'busy' | 'error'>('')
async function takeHandoff(token: string) {
  handoff.value = 'busy'; error.value = ''
  router.replace({ query: { ...route.query, bh: undefined } })
  try { handoff.value = ''; done(await auth.botHandoff(token)) } catch (e) { handoff.value = 'error'; error.value = (e as Error).message }
}

onMounted(() => {
  if (typeof route.query.bh === 'string' && route.query.bh) return takeHandoff(route.query.bh)
  if (auth.isAuthed && !auth.ticket) router.replace(next.value)
})
// Вход завершился сам (подтвердили в боте, пока приложение было свёрнуто или перезапускалось)
watch(() => auth.isAuthed, (v) => { if (v && !auth.ticket) router.replace(next.value) })
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-md px-4">
    <!-- Подтверждение почты после регистрации -->
    <template v-if="verifyEmail">
      <h1 class="h-serif pt-8 text-3xl">Проверьте почту</h1>
      <div class="card mt-6 p-5 text-center">
        <div class="mx-auto grid h-14 w-14 place-items-center rounded-full bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300"><Icon name="mail" :size="26" /></div>
        <p class="mt-3 text-sm muted">Мы отправили ссылку для подтверждения на <b>{{ verifyEmail }}</b>. Откройте письмо и нажмите кнопку — после этого можно войти.</p>
        <p class="mt-2 text-xs muted">Письма нет? Проверьте «Спам» или отправьте ещё раз.</p>
        <p v-if="error" class="mt-3 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
        <p v-if="resent" class="mt-3 text-sm text-emerald-700 dark:text-emerald-400">Письмо отправлено повторно.</p>
        <div class="mt-4 flex gap-2">
          <button class="btn-ghost flex-1" :disabled="busy" @click="verifyEmail = ''">Ко входу</button>
          <button class="btn-primary flex-1" :disabled="busy || resent" @click="resend">Отправить ещё раз</button>
        </div>
      </div>
    </template>

    <!-- Первый вход новым способом: создать аккаунт или войти в существующий -->
    <template v-else-if="auth.ticket && !haveAccount">
      <h1 class="h-serif pt-8 text-3xl">Почти готово</h1>
      <div class="card mt-6 p-5">
        <div class="flex items-center gap-3">
          <BrandMark :name="auth.ticket.provider" :size="44" />
          <div class="min-w-0">
            <p class="font-semibold">Первый вход через {{ auth.ticket.provider_label }}</p>
            <p v-if="auth.ticket.name" class="truncate text-sm muted">{{ auth.ticket.name }}</p>
          </div>
        </div>
        <p v-if="auth.ticket.hint" class="mt-4 rounded-2xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-100">
          {{ auth.ticket.hint }} Войдите в него — {{ auth.ticket.provider_label }} привяжется, и заказы останутся вместе.
        </p>
        <p v-else class="mt-4 text-sm muted">Если вы уже заказывали у нас — войдите в свой аккаунт, и {{ auth.ticket.provider_label }} привяжется к нему. Заказы и корзина останутся вместе.</p>
        <p v-if="error" class="mt-3 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
        <div class="mt-5 space-y-2">
          <button class="w-full" :class="auth.ticket.hint ? 'btn-ghost' : 'btn-primary'" :disabled="busy" @click="haveAccount = true">У меня уже есть аккаунт</button>
          <button class="w-full" :class="auth.ticket.hint ? 'btn-primary' : 'btn-ghost'" :disabled="busy" @click="create">Создать новый аккаунт</button>
        </div>
      </div>
      <button class="mt-4 w-full text-center text-sm muted" @click="forget">Войти другим способом</button>
    </template>

    <template v-else-if="handoff">
      <h1 class="h-serif pt-8 text-3xl">Вход</h1>
      <div class="card mt-6 p-5 text-center text-sm">
        <p v-if="handoff === 'busy'" class="muted">Входим…</p>
        <template v-else>
          <p class="text-wine-600 dark:text-wine-300">{{ error }}</p>
          <button class="btn-primary mt-4 w-full" @click="handoff = ''; error = ''">Войти заново</button>
        </template>
      </div>
    </template>

    <!-- Обычный вход (или вход в существующий аккаунт для привязки нового способа) -->
    <template v-else>
      <h1 class="h-serif pt-8 text-3xl">{{ auth.ticket ? 'Вход в ваш аккаунт' : 'Вход' }}</h1>
      <p class="mt-1 text-sm muted">
        <template v-if="auth.ticket">Войдите способом, которым пользовались раньше, — {{ auth.ticket.provider_label }} привяжется к аккаунту.</template>
        <template v-else>Один аккаунт для сайта, Telegram и MAX: заказы и корзина видны везде.</template>
      </p>
      <div class="mt-6">
        <LoginMethods :exclude="auth.ticket?.provider" :next="next" @done="done" @verify="(e) => { verifyEmail = e; resent = false }" />
      </div>
      <button v-if="auth.ticket" class="mt-4 w-full text-center text-sm muted" @click="haveAccount = false">← Назад</button>
    </template>
  </main>
</template>
