<script setup lang="ts">
// Заметная кнопка «Установить как приложение» в профиле. Android/Chrome — системное окно установки;
// iPhone — короткая инструкция в шторке (Safari не умеет ставить сайт по кнопке). В установленном
// приложении и внутри Telegram/MAX не показываем.
import { ref } from 'vue'
import { inMessenger } from '@/composables/telegram'
import { usePush } from '@/composables/push'
import BottomSheet from '@/components/BottomSheet.vue'
import Icon from '@/components/Icon.vue'

const { isIOS, isStandalone, installEvent, install } = usePush()
const show = !inMessenger() && !isStandalone()
const ios = isIOS()
const help = ref(false)
async function go() {
  if (installEvent.value) await install()
  else help.value = true
}
</script>

<template>
  <template v-if="show">
    <button type="button" class="flex w-full items-center gap-3 rounded-3xl bg-gradient-to-br from-wine-700 to-wine-900 p-4 text-left text-white shadow-lift transition active:scale-[.99]" @click="go">
      <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-white/15"><Icon name="install" :size="22" /></span>
      <span class="min-w-0 flex-1">
        <span class="block font-semibold">Установить как приложение</span>
        <span class="block text-xs text-white/75">Значок на экране, открывается без браузера, уведомления о заказах</span>
      </span>
      <Icon name="chevron" class="shrink-0 opacity-70" />
    </button>
    <BottomSheet :open="help" title="Установить на телефон" @close="help = false">
      <ol v-if="ios" class="space-y-3 pb-3 text-sm">
        <li class="flex gap-3"><span class="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-wine-700 text-xs font-bold text-white">1</span>
          <span>Откройте этот сайт в <b>Safari</b> (в других браузерах на iPhone пункта может не быть).</span></li>
        <li class="flex gap-3"><span class="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-wine-700 text-xs font-bold text-white">2</span>
          <span>Нажмите <b>«Поделиться»</b> — квадрат со стрелкой вверх внизу экрана.</span></li>
        <li class="flex gap-3"><span class="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-wine-700 text-xs font-bold text-white">3</span>
          <span>Пролистайте и выберите <b>«На экран „Домой“»</b>, затем <b>«Добавить»</b>.</span></li>
      </ol>
      <ol v-else class="space-y-3 pb-3 text-sm">
        <li class="flex gap-3"><span class="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-wine-700 text-xs font-bold text-white">1</span>
          <span>Откройте меню браузера — <b>⋮</b> в правом верхнем углу.</span></li>
        <li class="flex gap-3"><span class="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-wine-700 text-xs font-bold text-white">2</span>
          <span>Выберите <b>«Установить приложение»</b> или <b>«Добавить на главный экран»</b>.</span></li>
      </ol>
      <button class="btn-primary mb-2 w-full" @click="help = false">Понятно</button>
    </BottomSheet>
  </template>
</template>
