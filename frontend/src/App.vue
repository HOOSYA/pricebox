<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import BottomNav from '@/components/BottomNav.vue'
import TopBar from '@/components/TopBar.vue'
import OfflineBadge from '@/components/OfflineBadge.vue'
import { tg } from '@/composables/telegram'
import { useInfo } from '@/stores/info'

useInfo().load().catch(() => {})

const route = useRoute()
const router = useRouter()
const isAdmin = computed(() => !!route.meta.admin || !!route.meta.bare) // bare — без шапки и меню магазина (мастер настройки)

// Кнопка «Назад» Telegram на внутренних страницах Mini App
const back = () => router.back()
watch(() => route.path, (p) => {
  const b = tg()?.BackButton
  if (!b) return
  b.offClick(back)
  if (p === '/') b.hide()
  else { b.onClick(back); b.show() }
}, { immediate: true })
</script>

<template>
  <TopBar v-if="!isAdmin" />
  <RouterView v-slot="{ Component }">
    <Transition name="fade" mode="out-in"><component :is="Component" /></Transition>
  </RouterView>
  <BottomNav v-if="!isAdmin" />
  <OfflineBadge />
</template>
