<script setup lang="ts">
// Все способы входа одним блоком: Telegram и MAX (через бота), VK ID, почта — ссылкой или паролем.
// Используется на странице входа и на экране «У меня уже есть аккаунт» (exclude — уже выбранный способ).
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { isNativeApp } from '@/composables/native'
import { useAuth, type MagicWait } from '@/stores/auth'
import { ApiError } from '@/api/client'
import { isMiniApp } from '@/composables/telegram'
import Icon from '@/components/Icon.vue'
import BrandMark from './BrandMark.vue'
import BotWait from './BotWait.vue'

const props = defineProps<{ exclude?: string; next?: string }>()
const emit = defineEmits<{ done: [status: string]; verify: [email: string] }>()
const auth = useAuth()
const p = computed(() => auth.providers)
const bot = ref<'telegram' | 'max' | null>(null)
type Mode = 'magic' | 'password' | 'register' | 'forgot'
const mode = ref<Mode>('password')
const form = ref({ email: '', password: '', name: '' })
const busy = ref(false)
const error = ref('')
const notice = ref('')
const sent = ref('')
// Ожидание ссылки на этом устройстве: открыли в этом же браузере — входим сами; на другом устройстве — там
// можно разрешить вход и сюда, нажав код, показанный здесь (wait.pin)
const wait = ref<MagicWait | null>(null)
const waitState = ref<'wait' | 'elsewhere' | 'cancelled' | 'expired'>('wait')
let waitTimer: ReturnType<typeof setTimeout> | null = null
function stopWait() { if (waitTimer) clearTimeout(waitTimer); waitTimer = null }
async function pollMagic() {
  waitTimer = null
  const w = wait.value
  if (!w || !sent.value) return
  if (Date.now() > w.exp) { waitState.value = 'expired'; return }
  if (document.visibilityState === 'visible') {
    try {
      const st = await auth.magicPoll(w.rid)
      if (wait.value !== w) return
      if (st === 'ok' || st === 'here') { wait.value = null; finish('ok'); return }
      if (st === 'cancelled' || st === 'expired') { waitState.value = st; return }
      waitState.value = st
    } catch { /* сеть моргнула — спросим ещё раз */ }
  }
  waitTimer = setTimeout(pollMagic, 2500)
}
function resetSent() { stopWait(); sent.value = ''; wait.value = null; waitState.value = 'wait' }
onBeforeUnmount(stopWait)
const tgBox = ref<HTMLElement | null>(null)

const show = (k: string) => props.exclude !== k
const emailModes = computed(() => {
  const m: { k: Mode; l: string }[] = []
  if (p.value?.email_magic) m.push({ k: 'magic', l: 'По ссылке' })
  if (p.value?.email_password) m.push({ k: 'password', l: 'Пароль' }, { k: 'register', l: 'Регистрация' })
  return m
})

async function run(fn: () => Promise<unknown>) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await fn() } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const finish = (status: string) => emit('done', status)

const submit = () => run(async () => {
  const { email, password, name } = form.value
  if (mode.value === 'magic') {
    stopWait()
    wait.value = await auth.magic(email); waitState.value = 'wait'
    sent.value = email.trim().toLowerCase()
    if (wait.value) waitTimer = setTimeout(pollMagic, 2500)
    return
  }
  if (mode.value === 'forgot') {
    await auth.forgot(email)
    notice.value = 'Если такая почта зарегистрирована, мы отправили ссылку для нового пароля.'
    return
  }
  if (mode.value === 'register') {
    if (await auth.register(email, password, name)) finish('ok')
    else emit('verify', email.trim().toLowerCase())
    return
  }
  try { finish(await auth.loginEmail(email, password)) } catch (e) {
    if (e instanceof ApiError && e.data?.code === 'email_unverified') { emit('verify', email.trim().toLowerCase()); return }
    throw e
  }
})

onMounted(async () => {
  const pr = await auth.loadProviders().catch(() => null)
  if (pr) mode.value = pr.email_magic ? 'magic' : 'password'
  await nextTick()
  // Виджет Telegram (если включён разработчиком и настроен /setdomain) — дополнительно к входу через бота
  // В приложении всплывающее окно виджета не работает — там вход через бота (открывается приложение Telegram)
  if (pr?.telegram_widget && pr.telegram_bot && tgBox.value && show('telegram') && !isNativeApp()) {
    ;(window as any).onTelegramAuth = (user: Record<string, unknown>) => run(async () => finish(await auth.loginTelegramWidget(user)))
    const s = document.createElement('script')
    s.src = 'https://telegram.org/js/telegram-widget.js?22'
    s.async = true
    s.dataset.telegramLogin = pr.telegram_bot
    s.dataset.size = 'large'
    s.dataset.radius = '14'
    s.dataset.onauth = 'onTelegramAuth(user)'
    s.dataset.requestAccess = 'write'
    tgBox.value.appendChild(s)
  }
})
</script>

<template>
  <BotWait v-if="bot" :provider="bot" @done="finish" @cancel="bot = null" />

  <div v-else-if="p" class="space-y-3">
    <button v-if="p.telegram && show('telegram') && !isMiniApp()" class="card flex h-14 w-full items-center gap-3 px-3 font-semibold transition hover:shadow-lift active:scale-[.99] disabled:opacity-50" :disabled="busy" @click="bot = 'telegram'">
      <BrandMark name="telegram" /><span class="flex-1 text-left">Войти через Telegram</span><Icon name="chevron" :size="18" class="muted" />
    </button>
    <div v-if="p.telegram_widget && show('telegram')" ref="tgBox" class="flex min-h-10 justify-center" />
    <button v-if="p.max && show('max')" class="card flex h-14 w-full items-center gap-3 px-3 font-semibold transition hover:shadow-lift active:scale-[.99] disabled:opacity-50" :disabled="busy" @click="bot = 'max'">
      <BrandMark name="max" /><span class="flex-1 text-left">Войти через MAX</span><Icon name="chevron" :size="18" class="muted" />
    </button>
    <button v-if="p.vk && show('vk')" class="card flex h-14 w-full items-center gap-3 px-3 font-semibold transition hover:shadow-lift active:scale-[.99] disabled:opacity-50" :disabled="busy" @click="run(() => auth.startVk(false, next))">
      <BrandMark name="vk" /><span class="flex-1 text-left">Войти через VK ID</span><Icon name="chevron" :size="18" class="muted" />
    </button>

    <template v-if="p.email && emailModes.length">
      <div v-if="p.telegram || p.max || p.vk" class="flex items-center gap-3 py-1 text-xs muted">
        <span class="h-px flex-1 bg-wine-100 dark:bg-night-line" />или по почте<span class="h-px flex-1 bg-wine-100 dark:bg-night-line" />
      </div>

      <div v-if="sent" class="card p-5 text-center">
        <div class="mx-auto grid h-12 w-12 place-items-center rounded-full bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300"><Icon name="mail" :size="22" /></div>
        <p class="mt-3 font-semibold">Ссылка отправлена</p>
        <p class="mt-1 text-sm muted">Откройте письмо на <b>{{ sent }}</b> и нажмите ссылку — вход выполнится там, где вы её откроете. Ссылка действует 30 минут.</p>
        <template v-if="wait">
          <p v-if="waitState === 'wait'" class="mt-3 text-sm">Откроете на этом устройстве — эта страница войдёт сама.<br>
            На другом — там можно войти и сюда: нажмите код <b class="text-lg">{{ wait.pin }}</b>.</p>
          <p v-else-if="waitState === 'elsewhere'" class="mt-3 rounded-xl bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-200">
            Ссылку открыли на другом устройстве — там выполнен вход. Чтобы войти и здесь, нажмите там код <b class="text-lg">{{ wait.pin }}</b>.
            Никому не называйте этот код.</p>
          <p v-else-if="waitState === 'cancelled'" class="mt-3 text-sm text-wine-600 dark:text-wine-300">Вход на этом устройстве не разрешён. Запросите ссылку заново и откройте её здесь.</p>
          <p v-else class="mt-3 text-sm muted">Время ожидания вышло — запросите ссылку заново.</p>
        </template>
        <p class="mt-2 text-xs muted">Письма нет? Проверьте «Спам».</p>
        <button class="btn-ghost mt-4 w-full" @click="resetSent">Изменить почту</button>
      </div>

      <div v-else class="card p-5">
        <div v-if="emailModes.length > 1 && mode !== 'forgot'" class="mb-4 flex gap-1 rounded-2xl bg-wine-50 p-1 text-sm font-semibold dark:bg-night-line">
          <button v-for="m in emailModes" :key="m.k" type="button" class="h-10 flex-1 rounded-xl px-2 transition"
            :class="mode === m.k ? 'bg-white text-wine-800 shadow-sm dark:bg-night-card dark:text-white' : 'muted'" @click="mode = m.k; error = ''">{{ m.l }}</button>
        </div>
        <form class="space-y-3" @submit.prevent="submit">
          <p v-if="mode === 'magic'" class="text-sm muted">Пришлём ссылку для входа — пароль не нужен. Если аккаунта ещё нет, создадим.</p>
          <p v-if="mode === 'forgot'" class="text-sm muted">Пришлём ссылку, по которой можно задать новый пароль.</p>
          <input v-if="mode === 'register'" v-model="form.name" class="input" placeholder="Имя" autocomplete="name" />
          <input v-model="form.email" class="input" type="email" placeholder="Почта" autocomplete="email" required />
          <input v-if="mode === 'password' || mode === 'register'" v-model="form.password" class="input" type="password"
            :minlength="mode === 'register' ? 8 : undefined" :placeholder="mode === 'register' ? 'Пароль (от 8 символов)' : 'Пароль'"
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'" required />
          <p v-if="error" class="text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
          <p v-if="notice" class="flex gap-2 text-sm text-emerald-700 dark:text-emerald-400"><Icon name="check" :size="18" class="shrink-0" />{{ notice }}</p>
          <button class="btn-primary w-full" :disabled="busy">
            {{ { magic: 'Получить ссылку', password: 'Войти', register: 'Зарегистрироваться', forgot: 'Отправить ссылку' }[mode] }}
          </button>
          <button v-if="mode === 'password' && p.password_reset" type="button" class="w-full text-center text-sm muted" @click="mode = 'forgot'">Забыли пароль?</button>
          <button v-if="mode === 'forgot'" type="button" class="w-full text-center text-sm muted" @click="mode = 'password'">Назад</button>
        </form>
      </div>
    </template>
    <p v-else-if="error" class="text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
  </div>
</template>

