<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import BottomNav from '@/components/BottomNav.vue'
import TopBar from '@/components/TopBar.vue'
import OfflineBadge from '@/components/OfflineBadge.vue'
import AppUpdate from '@/components/AppUpdate.vue'
import PhotoViewer from '@/components/PhotoViewer.vue'
import { viewer } from '@/composables/viewer'
import { tg } from '@/composables/telegram'
import { useInfo } from '@/stores/info'

useInfo().load().catch(() => {})

const route = useRoute()
const router = useRouter()
const isAdmin = computed(() => !!route.meta.admin || !!route.meta.bare) // bare — без шапки и меню магазина (мастер настройки)

// Фото каталога у клиентов не сохраняются долгим нажатием / правой кнопкой (в управлении — можно).
// Полностью защитить картинку в браузере нельзя, но «Сохранить изображение» из меню пропадает.
watch(isAdmin, (a) => document.documentElement.classList.toggle('client-ui', !a), { immediate: true })
document.addEventListener('contextmenu', (e) => {
  const t = e.target as HTMLElement | null
  if (!isAdmin.value && t && (t.tagName === 'IMG' || t.closest('.no-save'))) e.preventDefault()
})

// Кнопка «Назад» Telegram на внутренних страницах Mini App. Открыли сразу внутреннюю страницу (кнопка бота
// «Мой заказ», ссылка из уведомления) — истории нет, router.back() ничего не делал, кнопка «не работала»: идём на главную.
const back = () => {
  const st = window.history.state as { back?: string | null } | null
  if (st?.back) router.back()
  else router.replace(route.path.startsWith('/admin') ? '/admin' : '/')
}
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
    <Transition name="page" mode="out-in"><component :is="Component" /></Transition>
  </RouterView>
  <BottomNav v-if="!isAdmin" />
  <OfflineBadge />
  <AppUpdate />
  <PhotoViewer :product-id="viewer?.id ?? null" :title="viewer?.title" :first="viewer?.first" @close="viewer = null" />
</template>
