<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '@/api/client'
import Icon from '@/components/Icon.vue'

interface Credit { key: string; title: string; author: string; license: string; license_url: string; source: string; thumb: string | null }
const items = ref<Credit[]>([])
onMounted(async () => { items.value = await api<Credit[]>('/public/credits') })
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-3xl px-4">
    <header class="flex items-center gap-2 py-5">
      <RouterLink to="/profile" class="grid h-10 w-10 place-items-center rounded-full hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Назад"><Icon name="back" /></RouterLink>
      <h1 class="h-serif text-3xl">Авторы фото</h1>
    </header>
    <p class="text-sm muted">Иллюстрации видов цветов — фотографии с Wikimedia Commons под свободными лицензиями. Фото в карточке может показывать вид, а не конкретный сорт.</p>
    <ul class="card mt-4 divide-y divide-wine-50 dark:divide-night-line">
      <li v-for="c in items" :key="c.key" class="flex items-center gap-3 px-4 py-2.5 text-sm">
        <img v-if="c.thumb" :src="c.thumb" alt="" class="h-12 w-10 shrink-0 rounded-xl object-cover" loading="lazy" />
        <div class="min-w-0 flex-1">
          <p class="font-medium">{{ c.title }}</p>
          <p class="truncate text-xs muted">{{ c.author }} ·
            <a :href="c.license_url" target="_blank" rel="noopener" class="underline">{{ c.license }}</a> ·
            <a :href="c.source" target="_blank" rel="noopener" class="underline">источник</a></p>
        </div>
      </li>
    </ul>
  </main>
</template>
