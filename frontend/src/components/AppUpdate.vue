<script setup lang="ts">
// Приложение Android: вышла новая версия (номер сборки на сайте больше установленной) — карточка «Обновить».
// Номер последней сборки — /media/uploads/app/android.json, его пишет выкладка APK.
// Сборки с меткой «dl» (1.0.5+) скачивают APK сами и открывают установщик; старые — открывают загрузку в Chrome.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { isNativeApp, nativePlatform, plugins } from '@/composables/native'
import Icon from './Icon.vue'

const APK = '/media/uploads/app/android.apk'
const latest = ref<{ version: string; build: number } | null>(null)
const phase = ref<'' | 'loading' | 'manual'>('')
const copied = ref(false)
const enabled = isNativeApp() && nativePlatform() === 'android'
let lastCheck = 0

async function check() {
  if (!enabled || Date.now() - lastCheck < 10 * 60_000) return
  lastCheck = Date.now()
  try {
    const info = await plugins().App?.getInfo()
    const r = await fetch('/media/uploads/app/android.json', { cache: 'no-store' })
    if (!info || !r.ok) return
    const v = (await r.json()) as { version: string; build: number }
    if (+v.build > +info.build && sessionStorage.getItem('app-update-later') !== String(v.build)) latest.value = v
  } catch { /* нет сети — проверим позже */ }
}

const url = () => `${location.origin}${APK}?v=${latest.value?.build ?? ''}`
function update() {
  if (/\bdl\b/.test(navigator.userAgent)) {
    // оболочка сама скачает и откроет установщик (уведомление о загрузке — в шторке)
    phase.value = 'loading'
    location.href = url()
    return
  }
  // старая сборка не умеет скачивать — отдаём загрузку Chrome; если его нет, покажем ссылку
  location.href = 'googlechrome://navigate?url=' + encodeURIComponent(url())
  setTimeout(() => { if (!document.hidden) phase.value = 'manual' }, 1500)
}
function later() {
  if (latest.value) sessionStorage.setItem('app-update-later', String(latest.value.build))
  latest.value = null
}
async function copy() {
  try { await navigator.clipboard.writeText(url()); copied.value = true } catch { /* нет доступа к буферу */ }
}

const onVis = () => { if (!document.hidden) check() }
onMounted(() => { setTimeout(check, 2500); document.addEventListener('visibilitychange', onVis) })
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVis))
</script>

<template>
  <Transition enter-from-class="-translate-y-4 opacity-0" leave-to-class="-translate-y-4 opacity-0">
    <div v-if="latest" class="fixed inset-x-3 z-[66] mx-auto max-w-md transition duration-200" :style="{ top: 'calc(var(--safe-top) + 8px)' }" role="status">
      <div class="card flex items-center gap-3 p-3 pl-4 shadow-lift">
        <span class="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-wine-50 text-wine-700 dark:bg-night-line dark:text-wine-200"><Icon name="download" :size="20" /></span>
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold leading-tight">Новая версия {{ latest.version }}</p>
          <p class="mt-0.5 text-xs leading-snug muted">
            <template v-if="phase === 'loading'">Скачивается — затем нажмите «Установить»</template>
            <template v-else-if="phase === 'manual'">Откройте ссылку в браузере и установите файл</template>
            <template v-else>Обновите приложение — займёт минуту</template>
          </p>
        </div>
        <button v-if="phase === 'manual'" class="btn-primary h-10 shrink-0 px-4 text-sm" @click="copy">{{ copied ? 'Скопировано' : 'Копировать' }}</button>
        <button v-else class="btn-primary h-10 shrink-0 px-4 text-sm" :disabled="phase === 'loading'" @click="update">Обновить</button>
        <button class="-mr-1 grid h-9 w-9 shrink-0 place-items-center rounded-full muted" aria-label="Позже" @click="later"><Icon name="x" :size="18" /></button>
      </div>
    </div>
  </Transition>
</template>
