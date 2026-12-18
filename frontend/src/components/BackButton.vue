<script setup lang="ts">
// Кнопка «Назад» на внутренних страницах: не все знают про свайп. Возвращает туда, откуда пришли
// (сохраняя прокрутку и фильтры списка), а если страницу открыли по ссылке — в раздел `to`.
import { useRouter } from 'vue-router'
import Icon from './Icon.vue'

// direct — всегда в `to` (например, из карточки, где листали «следующая/предыдущая»)
const props = defineProps<{ to: string | Record<string, unknown>; label?: string; direct?: boolean }>()
const router = useRouter()
function go() {
  const st = window.history.state as { back?: string | null } | null
  if (st?.back && !props.direct) router.back()
  else router.push(props.to as string)
}
</script>

<template>
  <button type="button" class="inline-flex h-10 max-w-full items-center gap-1 rounded-full bg-white pl-2 pr-4 text-sm font-semibold text-wine-800 shadow-card transition active:scale-[.97] dark:bg-night-card dark:text-wine-100"
    :aria-label="label ? `Назад: ${label}` : 'Назад'" @click="go">
    <Icon name="back" :size="20" class="shrink-0" /><span class="truncate"><slot>{{ label || 'Назад' }}</slot></span>
  </button>
</template>
