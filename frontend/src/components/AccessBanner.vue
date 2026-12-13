<script setup lang="ts">
// Баннер «цены после одобрения»: гостю — войти, на проверке — ждать (страница сама обновится), отклонён — к менеджеру.
import { onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useAuth } from '@/stores/auth'
import { useAccess } from '@/composables/access'
import Icon from './Icon.vue'

withDefaults(defineProps<{ compact?: boolean }>(), { compact: false })
const auth = useAuth()
const router = useRouter()
const { state } = useAccess()
let timer: number | undefined
// Пока аккаунт на проверке — раз в 20 секунд спрашиваем статус: одобрили — сразу показываем цены
watch(state, (s) => {
  clearInterval(timer)
  if (s === 'pending') timer = window.setInterval(async () => {
    await auth.refresh()
    if (auth.customer?.access === 'approved') location.reload()
  }, 20_000)
}, { immediate: true })
onBeforeUnmount(() => clearInterval(timer))
const login = () => router.push({ path: '/login', query: { next: router.currentRoute.value.fullPath } })

</script>

<template>
  <div v-if="state !== 'open'" class="flex items-start gap-3 rounded-2xl p-4 text-sm"
    :class="state === 'rejected' ? 'bg-red-50 text-red-900 dark:bg-red-900/20 dark:text-red-100' : 'bg-amber-50 text-amber-950 dark:bg-amber-900/20 dark:text-amber-50'">
    <Icon :name="state === 'guest' ? 'user' : state === 'pending' ? 'clock' : 'alert'" :size="20" class="mt-0.5 shrink-0" />
    <div class="min-w-0 flex-1">
      <template v-if="state === 'guest'">
        <p class="font-semibold">Цены видны после входа</p>
        <p v-if="!compact" class="mt-0.5 opacity-80">Зарегистрируйтесь или войдите — менеджер проверит аккаунт и откроет цены и заказ.</p>
        <button class="btn-primary mt-3 h-9 px-4 text-sm" @click="login">Войти или зарегистрироваться</button>
      </template>
      <template v-else-if="state === 'pending'">
        <p class="font-semibold">Аккаунт на проверке</p>
        <p v-if="!compact" class="mt-0.5 opacity-80">Менеджер проверит данные и откроет цены и оформление заказа — обычно в течение рабочего дня. Мы сообщим в Telegram или на почту, страница обновится сама.</p>
      </template>
      <template v-else>
        <p class="font-semibold">Регистрация не подтверждена</p>
        <p v-if="!compact" class="mt-0.5 opacity-80">Если это ошибка — напишите менеджеру, он всё проверит.</p>
      </template>
    </div>
  </div>
</template>
