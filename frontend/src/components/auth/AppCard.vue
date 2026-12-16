<script setup lang="ts">
// Профиль → «Приложение»: установить сайт на главный экран и включить уведомления на этом устройстве.
// Внутри Telegram и MAX не показываем: там уведомления приходят в мессенджер.
import { computed } from 'vue'
import { inMessenger } from '@/composables/telegram'
import { usePush } from '@/composables/push'
import Icon from '@/components/Icon.vue'

const { state, busy, error, enable, disable, isIOS, isStandalone, installEvent, install } = usePush()
const hidden = inMessenger()
const standalone = isStandalone()
const ios = isIOS()
const hint = computed(() => ({
  'unsupported': 'Этот браузер не поддерживает уведомления.',
  'ios-install': 'На iPhone уведомления работают в установленном приложении — добавьте сайт на экран «Домой».',
  'denied': 'Уведомления запрещены в настройках браузера для этого сайта.',
  'off': 'Статусы заказов и ответы менеджера — сразу на телефон.',
  'on': 'Включены на этом устройстве.',
}[state.value]))
</script>

<template>
  <section v-if="!hidden" class="card mt-4 p-5">
    <p class="text-sm font-semibold">Приложение</p>

    <!-- Установка на главный экран -->
    <div v-if="!standalone" class="mt-3 flex items-start gap-3">
      <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="download" :size="20" /></span>
      <div class="min-w-0 flex-1">
        <p class="text-sm font-medium">Установить на телефон</p>
        <p v-if="installEvent" class="text-xs muted">Откроется как приложение — без браузера и адресной строки.</p>
        <p v-else-if="ios" class="text-xs leading-relaxed muted">В Safari нажмите «Поделиться» <span aria-hidden="true">⎋</span> → «На экран „Домой“».</p>
        <p v-else class="text-xs leading-relaxed muted">В меню браузера выберите «Установить приложение» или «Добавить на главный экран».</p>
      </div>
      <button v-if="installEvent" class="btn-primary h-9 shrink-0 px-4 text-sm" @click="install">Установить</button>
    </div>

    <!-- Push-уведомления на этом устройстве -->
    <label class="mt-3 flex cursor-pointer items-start gap-3" :class="{ 'border-t border-wine-50 pt-3 dark:border-night-line': !standalone }">
      <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="bell" :size="20" /></span>
      <span class="min-w-0 flex-1">
        <span class="block text-sm font-medium">Уведомления на этом устройстве</span>
        <span class="block text-xs leading-relaxed muted">{{ hint }}</span>
      </span>
      <input v-if="state === 'on' || state === 'off'" type="checkbox" class="toggle mt-2.5" :checked="state === 'on'" :disabled="busy"
        @change="($event.target as HTMLInputElement).checked ? enable() : disable()" />
    </label>
    <p v-if="error" class="mt-2 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
  </section>
</template>
