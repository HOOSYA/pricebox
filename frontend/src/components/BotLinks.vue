<script setup lang="ts">
// Кнопки «Прайс в Telegram / MAX» в первом экране главной. Видны только боты, чей токен задан в админке;
// внутри мини-приложения мессенджера не показываются — клиент уже там.
import { computed } from 'vue'
import { useInfo } from '@/stores/info'
import { inMessenger } from '@/composables/telegram'
import BrandMark from '@/components/auth/BrandMark.vue'

const info = useInfo()
const links = computed(() => {
  if (inMessenger()) return []
  const b = info.info?.bots
  return [
    b?.telegram && { key: 'telegram' as const, label: 'Telegram', href: `https://t.me/${b.telegram}` },
    b?.max && { key: 'max' as const, label: 'MAX', href: `https://max.ru/${b.max}` },
  ].filter(Boolean) as { key: 'telegram' | 'max'; label: string; href: string }[]
})
</script>

<template>
  <div v-if="links.length" class="flex flex-wrap items-center gap-2">
    <span class="mr-1 text-sm text-wine-100/80">Прайс и заказы в мессенджере:</span>
    <a v-for="l in links" :key="l.key" :href="l.href" target="_blank" rel="noopener"
      class="flex h-10 items-center gap-2 rounded-2xl bg-white/12 py-1 pl-1 pr-3.5 text-sm font-semibold text-white ring-1 ring-white/20 transition hover:bg-white/20 active:scale-[.98]">
      <BrandMark :name="l.key" :size="32" />{{ l.label }}
    </a>
  </div>
</template>
