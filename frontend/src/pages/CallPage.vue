<script setup lang="ts">
// Переходник для звонка из Telegram/MAX: открывается во внешнем браузере и сразу передаёт номер в звонилку.
// Если браузер не позвонил сам (нужно нажатие) — большая кнопка «Позвонить» и «Скопировать».
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '@/components/Icon.vue'
import { telHref } from '@/composables/telegram'

const route = useRoute()
const phone = computed(() => String(route.query.n ?? '').replace(/[^\d+]/g, '').slice(0, 20))
const copied = ref(false)
onMounted(() => { if (phone.value.length >= 5) location.href = telHref(phone.value) })
async function copy() {
  try { await navigator.clipboard.writeText(phone.value); copied.value = true } catch { /* нет доступа */ }
}
</script>

<template>
  <main class="pt-safe mx-auto grid min-h-[80dvh] max-w-sm place-items-center px-6 text-center">
    <div v-if="phone.length >= 5">
      <span class="mx-auto grid h-16 w-16 place-items-center rounded-full bg-wine-700 text-white"><Icon name="phone" :size="28" /></span>
      <p class="mt-5 text-sm muted">Звонок на номер</p>
      <p class="mt-1 text-3xl font-bold tabular-nums">{{ phone }}</p>
      <a :href="telHref(phone)" class="btn-primary mt-6 w-full text-base"><Icon name="phone" :size="20" />Позвонить</a>
      <button class="btn-ghost mt-2 w-full" @click="copy"><Icon :name="copied ? 'check' : 'note'" :size="18" />{{ copied ? 'Скопировано' : 'Скопировать номер' }}</button>
    </div>
    <p v-else class="muted">Номер не указан</p>
  </main>
</template>
