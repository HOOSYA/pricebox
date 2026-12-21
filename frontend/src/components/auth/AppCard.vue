<script setup lang="ts">
// Профиль → уведомления на этом устройстве (установка — InstallBanner).
// Внутри Telegram и MAX не показываем: там уведомления приходят в мессенджер.
import { computed } from 'vue'
import { inMessenger } from '@/composables/telegram'
import { usePush } from '@/composables/push'
import Icon from '@/components/Icon.vue'
import { isNativeApp, nativePlatform } from '@/composables/native'

const { state, busy, error, enable, disable } = usePush()
const hidden = inMessenger()
const hint = computed(() => ({
  'unsupported': nativePlatform() === 'ios' ? 'На iPhone уведомления приходят от сайта на экране «Домой»: откройте tsvetomania-opt.ru в Safari → «Поделиться» → «На экран „Домой“», войдите и включите уведомления там.'
    : isNativeApp() ? 'В этой версии приложения уведомлений нет — обновите приложение. Пока они приходят в Telegram или MAX, если те подключены.' : 'Этот браузер не поддерживает уведомления.',
  'ios-install': 'На iPhone уведомления работают в установленном приложении — добавьте сайт на экран «Домой».',
  'denied': isNativeApp() ? 'Уведомления запрещены: Настройки телефона → Приложения → Цветомания Опт → Уведомления.' : 'Уведомления запрещены в настройках браузера для этого сайта.',
  'off': 'Статусы заказов и ответы менеджера — сразу на телефон.',
  'on': 'Включены на этом устройстве.',
}[state.value]))
</script>

<template>
  <section v-if="!hidden" class="card mt-4 p-5">
    <p class="text-sm font-semibold">Уведомления</p>

    <!-- Push-уведомления на этом устройстве -->
    <label class="mt-3 flex cursor-pointer items-start gap-3">
      <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="bell" :size="20" /></span>
      <span class="min-w-0 flex-1">
        <span class="block text-sm font-medium">Уведомления на этом устройстве</span>
        <span class="block text-xs leading-relaxed muted">{{ hint }}</span>
      </span>
      <input v-if="state === 'on' || state === 'off'" type="checkbox" class="toggle mt-2.5" :checked="state === 'on'" :disabled="busy"
        @change="($event.target as HTMLInputElement).checked ? enable() : disable()" />
    </label>
    <p v-if="error" class="mt-2 text-sm text-wine-600 dark:text-wine-300">{{ error }}</p>
    <RouterLink to="/net" class="mt-3 inline-flex items-center gap-1.5 text-xs font-medium text-wine-700 dark:text-wine-200"><Icon name="wifi-off" :size="14" />Плохо грузится? Проверить связь</RouterLink>
  </section>
</template>
