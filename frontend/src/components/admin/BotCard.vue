<script setup lang="ts">
// Карточка одного Telegram-бота в настройках: состояние, ввод токена из @BotFather, переподключение.
import { ref } from 'vue'
import Icon from '@/components/Icon.vue'

export interface BotStatus {
  configured: boolean; username: string | null; reachable: boolean | null; error: string | null
  source: 'admin' | 'env' | null
  inline?: boolean | null
  webhook: { ok: boolean; pending: number; last_error: string | null } | null
}
defineProps<{ title: string; hint: string; bot: BotStatus; canEdit: boolean; canStore: boolean; busy: boolean; tone: 'sky' | 'wine' }>()
const emit = defineEmits<{ save: [token: string]; remove: []; reconnect: [] }>()
const editing = ref(false)
const token = ref('')
function save() {
  emit('save', token.value.trim())
}
defineExpose({ done: () => { editing.value = false; token.value = '' } })
</script>

<template>
  <section class="card p-5">
    <div class="flex items-start gap-4">
      <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl"
        :class="tone === 'sky' ? 'bg-sky-100 text-sky-700 dark:bg-sky-900/40 dark:text-sky-300' : 'bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200'">
        <Icon :name="tone === 'sky' ? 'send' : 'user'" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="text-lg font-semibold">{{ title }}<template v-if="bot.username"> · <a :href="`https://t.me/${bot.username}`" target="_blank" rel="noopener" class="text-wine-700 dark:text-wine-300">@{{ bot.username }}</a></template></p>
        <p v-if="bot.reachable" class="text-sm text-emerald-700 dark:text-emerald-400">
          Работает<template v-if="bot.webhook && !bot.webhook.ok"> · webhook не подключён</template><template v-if="bot.source === 'env'"> · токен из настроек сервера</template>
        </p>
        <p v-else-if="bot.configured" class="text-sm text-red-700 dark:text-red-300">Нет связи с Telegram: {{ bot.error }}</p>
        <p v-else class="text-sm muted">Не подключён</p>
        <p class="mt-1 text-xs muted">{{ hint }}</p>
        <div v-if="bot.reachable && bot.inline === false" class="mt-3 rounded-2xl bg-amber-50 p-3 text-xs text-amber-900 dark:bg-amber-900/20 dark:text-amber-200">
          <p class="font-semibold">Поиск «@{{ bot.username }} роза» в любом чате выключен</p>
          <p class="mt-1">Включается только в Telegram: откройте <a href="https://t.me/BotFather" target="_blank" rel="noopener" class="font-semibold underline">@BotFather</a> →
            команда <code>/setinline</code> → выберите бота → отправьте подсказку, например «Название цветка…». Затем нажмите «Переподключить».</p>
        </div>
      </div>
    </div>

    <div v-if="canEdit" class="mt-4">
      <form v-if="editing || !bot.configured" class="flex flex-wrap items-end gap-2" @submit.prevent="save">
        <label class="block min-w-0 flex-1">
          <span class="mb-1 block text-xs font-medium muted">Токен из @BotFather (вида 123456789:AA…)</span>
          <input v-model="token" type="password" autocomplete="off" spellcheck="false" class="input h-11 font-mono text-sm" placeholder="123456789:AA…" :disabled="!canStore" />
        </label>
        <button class="btn-primary h-11" :disabled="busy || !canStore || token.trim().length < 30">Сохранить</button>
        <button v-if="editing" type="button" class="btn-ghost h-11" @click="editing = false; token = ''">Отмена</button>
      </form>
      <p v-if="!canStore" class="mt-2 text-xs text-red-700 dark:text-red-300">На сервере не задан ключ шифрования (SECRETS_KEY) — токен сохранить нельзя.</p>
      <div v-if="bot.configured && !editing" class="flex flex-wrap gap-2">
        <button class="btn-ghost h-10 text-sm" @click="editing = true"><Icon name="edit" :size="16" />Сменить токен</button>
        <button v-if="bot.reachable" class="btn-ghost h-10 text-sm" :disabled="busy" @click="emit('reconnect')"><Icon name="refresh" :size="16" />Переподключить</button>
        <button v-if="bot.source === 'admin'" class="btn-ghost h-10 text-sm text-red-700 dark:text-red-300" :disabled="busy" @click="emit('remove')"><Icon name="trash" :size="16" />Отключить</button>
      </div>
      <p class="mt-2 text-xs muted">Токен хранится зашифрованным и больше не показывается.</p>
    </div>
    <slot />
  </section>
</template>
