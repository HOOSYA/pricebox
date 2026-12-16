<script setup lang="ts">
// Вход/привязка через бота: ссылка на бота с одноразовым кодом → «Старт» → «Да, это я» → страница входит сама.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useAuth } from '@/stores/auth'
import { tg } from '@/composables/telegram'
import BrandMark from './BrandMark.vue'

const props = defineProps<{ provider: 'telegram' | 'max'; link?: boolean }>()
const emit = defineEmits<{ done: [status: string]; cancel: [] }>()
const auth = useAuth()
const url = ref('')
const error = ref('')
const state = ref<'start' | 'wait' | 'expired'>('start')
const NAME = { telegram: 'Telegram', max: 'MAX' }
let ctrl: AbortController | null = null

async function begin() {
  error.value = ''
  ctrl?.abort()
  ctrl = new AbortController()
  try {
    const r = await auth.botStart(props.provider, !!props.link)
    url.value = r.url
    state.value = 'wait'
    const res = await auth.botWait(r.code, ctrl.signal)
    if (res === 'expired') state.value = 'expired'
    else if (res === 'cancelled') { if (!ctrl.signal.aborted) emit('cancel') }
    else emit('done', res)
  } catch (e) { if (!ctrl?.signal.aborted) error.value = (e as Error).message }
}
const fallback = ref(false)
function open() {
  // Внутри Mini App Telegram ссылки t.me открываются средствами Telegram
  const w = tg()
  if (props.provider === 'telegram' && w?.openTelegramLink) return w.openTelegramLink(url.value)
  // На телефоне — сразу в приложение Telegram (tg://), без промежуточной страницы t.me: из установленного
  // на экран сайта она открывалась во встроенном браузере и после возврата оставалась белым экраном
  const m = url.value.match(/^https:\/\/t\.me\/(\w+)\?start=([\w-]+)$/)
  if (m && matchMedia('(pointer: coarse)').matches) {
    location.href = `tg://resolve?domain=${m[1]}&start=${m[2]}`
    setTimeout(() => (fallback.value = true), 1200)
    return
  }
  window.open(url.value, '_blank', 'noopener')
}
function openPage() { window.open(url.value, '_blank', 'noopener') }
function cancel() { ctrl?.abort(); auth.botForget(); emit('cancel') }
onMounted(begin)
onBeforeUnmount(() => ctrl?.abort())
</script>

<template>
  <div class="card p-5">
    <div class="flex items-center gap-3">
      <BrandMark :name="provider" :size="40" />
      <div class="min-w-0">
        <p class="font-semibold">{{ link ? `Привязка ${NAME[provider]}` : `Вход через ${NAME[provider]}` }}</p>
        <p class="text-xs muted">Подтвердите в боте — страница обновится сама</p>
      </div>
    </div>
    <ol class="mt-4 space-y-2 text-sm">
      <li class="flex gap-3"><span class="grid h-[22px] w-[22px] flex-none place-items-center rounded-full bg-wine-50 text-xs font-bold text-wine-700 dark:bg-night-line dark:text-wine-200">1</span><span>Откройте бота кнопкой ниже</span></li>
      <li class="flex gap-3"><span class="grid h-[22px] w-[22px] flex-none place-items-center rounded-full bg-wine-50 text-xs font-bold text-wine-700 dark:bg-night-line dark:text-wine-200">2</span><span>Нажмите <b>«Старт»</b> (или «Начать»)</span></li>
      <li class="flex gap-3"><span class="grid h-[22px] w-[22px] flex-none place-items-center rounded-full bg-wine-50 text-xs font-bold text-wine-700 dark:bg-night-line dark:text-wine-200">3</span><span>В сообщении бота нажмите <b>«Да, это я»</b></span></li>
    </ol>
    <p v-if="error" class="mt-3 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
    <template v-if="state === 'expired'">
      <p class="mt-3 text-sm muted">Время ожидания вышло.</p>
      <button class="btn-primary mt-3 w-full" @click="begin">Получить новую ссылку</button>
    </template>
    <template v-else>
      <button class="btn mt-4 w-full text-white" :class="provider === 'telegram' ? 'bg-[#229ED9]' : 'bg-gradient-to-r from-[#3E8BFF] to-[#8A3FFC]'"
        :disabled="!url" @click="open">Открыть {{ NAME[provider] }}</button>
      <button v-if="fallback" type="button" class="mt-2 w-full text-center text-xs font-medium text-wine-700 underline dark:text-wine-300" @click="openPage">
        Telegram не открылся? Открыть страницу бота</button>
      <p v-if="state === 'wait'" class="mt-3 flex items-center justify-center gap-2 text-xs muted">
        <span class="h-2 w-2 animate-pulse rounded-full bg-emerald-500" />Ждём подтверждения в боте…
      </p>
    </template>
    <button class="mt-2 w-full text-center text-sm muted" @click="cancel">Отмена</button>
  </div>
</template>

