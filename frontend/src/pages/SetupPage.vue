<script setup lang="ts">
// Первая настройка после установки: компания → направление → владелец. Ссылку с ключом печатает установщик.
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import { useAuth } from '@/stores/auth'
import { useInfo } from '@/stores/info'
import type { Customer } from '@/api/types'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuth()
const info = useInfo()

interface Preset { module: string; title: string; text: string }
const state = ref<{ needed: boolean; name: string; presets?: Preset[] } | null>(null)
// Отрасли — модули с пресетом (сервер: modules.presets); «Любые товары» — ядро без модуля
const options = computed(() => [{ module: '', title: 'Любые товары', text: 'Каталог из Excel-прайса: категории, цены, фото — без отраслевых особенностей' },
  ...(state.value?.presets || [])])
const step = ref(0)
const busy = ref(false)
const err = ref('')
const f = reactive({
  key: String(route.query.key || ''),
  company: '', tagline: '', phone: '',
  preset: '',
  name: '', email: '', password: '', password2: '',
})

onMounted(async () => {
  try { state.value = await api('/setup') } catch (e) { err.value = (e as Error).message }
})

const STEPS = ['Компания', 'Что продаёте', 'Владелец']
const okStep = computed(() => [
  f.company.trim().length > 0,
  true,
  f.name.trim() && /^\S+@\S+\.\S+$/.test(f.email.trim()) && f.password.length >= 8 && f.password === f.password2,
][step.value])
const pwHint = computed(() => f.password && f.password.length < 8 ? 'Не короче 8 символов'
  : f.password2 && f.password !== f.password2 ? 'Пароли не совпадают' : '')

async function next() {
  err.value = ''
  if (step.value < 2) { step.value++; return }
  busy.value = true
  try {
    const r = await api<{ token: string; customer: Customer }>('/setup', { method: 'POST', body: {
      key: f.key, company: f.company.trim(), tagline: f.tagline.trim(), phone: f.phone.trim(), preset: f.preset,
      name: f.name.trim(), email: f.email.trim(), password: f.password } })
    await auth.handle({ status: 'ok', token: r.token, customer: r.customer })
    await info.load(true)
    step.value = 3
  } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <main class="grid min-h-[100dvh] place-items-center px-4 py-8">
    <p v-if="!state && !err" class="text-sm muted">Загрузка…</p>

    <div v-else-if="state && !state.needed && step < 3" class="card w-full max-w-md p-7 text-center">
      <Icon name="check" :size="36" class="mx-auto text-emerald-600" />
      <h1 class="h-serif pt-3 text-2xl">Сайт уже настроен</h1>
      <p class="mt-2 text-sm muted">Мастер первой настройки больше не нужен — войдите в управление своим аккаунтом.</p>
      <RouterLink to="/admin" class="btn-primary mt-5 w-full">Управление</RouterLink>
    </div>

    <div v-else-if="step === 3" class="card w-full max-w-md p-7 text-center">
      <Icon name="check" :size="40" class="mx-auto text-emerald-600" />
      <h1 class="h-serif pt-3 text-2xl">Готово</h1>
      <p class="mt-2 text-sm muted">Вы — владелец «{{ f.company }}». Дальше в управлении: загрузите прайс, пригласите сотрудников, подключите почту и ботов.</p>
      <button class="btn-primary mt-5 w-full" @click="router.replace('/admin')">Перейти в управление</button>
    </div>

    <div v-else class="card w-full max-w-md p-7">
      <p class="text-xs font-semibold uppercase tracking-wide muted">Первая настройка · шаг {{ step + 1 }} из 3</p>
      <div class="mt-2 grid grid-cols-3 gap-1.5">
        <span v-for="(s, i) in STEPS" :key="s" class="h-1.5 rounded-full" :class="i <= step ? 'bg-wine-700 dark:bg-wine-400' : 'bg-wine-100 dark:bg-night-line'" />
      </div>
      <h1 class="h-serif pt-4 text-2xl">{{ STEPS[step] }}</h1>

      <form class="mt-4 space-y-3" @submit.prevent="okStep && !busy && next()">
        <template v-if="step === 0">
          <label class="block text-sm font-semibold">Название
            <input v-model="f.company" class="input mt-1 h-11" maxlength="200" placeholder="ООО «Оптторг»" autofocus />
          </label>
          <label class="block text-sm font-semibold">Чем занимаетесь <span class="font-normal muted">— строка под названием</span>
            <input v-model="f.tagline" class="input mt-1 h-11" maxlength="120" placeholder="Оптовые поставки" />
          </label>
          <label class="block text-sm font-semibold">Телефон для клиентов
            <input v-model="f.phone" class="input mt-1 h-11" maxlength="40" inputmode="tel" placeholder="+7 900 000-00-00" />
          </label>
          <p class="text-xs muted">Логотип, цвет и остальное — потом в Настройках → Компания.</p>
        </template>

        <template v-else-if="step === 1">
          <button v-for="o in options"
            :key="o.module" type="button" class="flex w-full items-start gap-3 rounded-2xl border-2 p-4 text-left transition"
            :class="f.preset === o.module ? 'border-wine-700 bg-wine-50/60 dark:border-wine-500 dark:bg-night-line/40' : 'border-wine-100 dark:border-night-line'"
            @click="f.preset = o.module">
            <span class="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border-2" :class="f.preset === o.module ? 'border-wine-700 dark:border-wine-400' : 'border-wine-200'">
              <span v-if="f.preset === o.module" class="h-2.5 w-2.5 rounded-full bg-wine-700 dark:bg-wine-400" /></span>
            <span><b class="block text-sm">{{ o.title }}</b><span class="mt-0.5 block text-xs muted">{{ o.text }}</span></span>
          </button>
          <p class="text-xs muted">Можно поменять в Настройках → Модули.</p>
        </template>

        <template v-else>
          <label class="block text-sm font-semibold">Ваше имя
            <input v-model="f.name" class="input mt-1 h-11" maxlength="200" autocomplete="name" />
          </label>
          <label class="block text-sm font-semibold">Почта для входа
            <input v-model="f.email" type="email" class="input mt-1 h-11" autocomplete="email" />
          </label>
          <label class="block text-sm font-semibold">Пароль
            <input v-model="f.password" type="password" class="input mt-1 h-11" autocomplete="new-password" />
          </label>
          <label class="block text-sm font-semibold">Пароль ещё раз
            <input v-model="f.password2" type="password" class="input mt-1 h-11" autocomplete="new-password" />
          </label>
          <p v-if="pwHint" class="text-xs font-medium text-red-700 dark:text-red-300">{{ pwHint }}</p>
          <label v-if="!route.query.key" class="block text-sm font-semibold">Ключ установки
            <input v-model="f.key" class="input mt-1 h-11 font-mono text-sm" />
          </label>
        </template>

        <p v-if="err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
        <div class="flex gap-2 pt-2">
          <button v-if="step > 0" type="button" class="btn-ghost h-11 px-4" @click="step--">Назад</button>
          <button type="submit" class="btn-primary h-11 flex-1" :disabled="!okStep || busy">{{ step < 2 ? 'Дальше' : busy ? 'Сохраняем…' : 'Готово' }}</button>
        </div>
      </form>
    </div>
  </main>
</template>
