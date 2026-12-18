<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useInfo } from '@/stores/info'
import { dateTime, dayMonth, plural, itemIcon } from '@/api/format'
import { useTheme } from '@/composables/theme'
import { tokens } from '@/api/client'
import { useAuth } from '@/stores/auth'
import Icon from '@/components/Icon.vue'
import BrandLogo from '@/components/BrandLogo.vue'
import AccessBanner from '@/components/AccessBanner.vue'
import SearchSuggest from '@/components/SearchSuggest.vue'
import BotLinks from '@/components/BotLinks.vue'
import { closesText, usePreorder } from '@/composables/preorder'

const info = useInfo()
const { preorder } = usePreorder()
const router = useRouter()
const { isDark, toggle } = useTheme()
const q = ref('')
const error = ref('')
const price = computed(() => info.info?.price)
const brand = computed(() => info.info?.brand)

onMounted(() => info.load().catch((e) => (error.value = e.message)))
const searchBox = ref<HTMLElement | null>(null)
const suggest = ref(false)
// На телефоне поле поиска поднимаем к верху экрана — под ним остаётся место для подсказок над клавиатурой
function onFocus() {
  suggest.value = true
  if (matchMedia('(pointer: coarse)').matches)
    setTimeout(() => { const y = (searchBox.value?.getBoundingClientRect().top ?? 0) + window.scrollY - 12; window.scrollTo({ top: y, behavior: 'smooth' }) }, 250)
}
function search() { router.push({ path: '/catalog', query: q.value.trim() ? { q: q.value.trim() } : {} }) }
// Сотрудник — кнопка «Управление» в шапке (как «В магазин» в управлении)
const authS = useAuth()
const isStaff = computed(() => !!authS.customer?.staff_role || !!tokens.staff)
</script>

<template>
  <main class="pt-safe pb-nav mx-auto max-w-5xl px-4 lg:pt-6">
    <header class="flex items-center justify-between py-4 lg:hidden">
      <div class="flex items-center gap-2.5">
        <BrandLogo :size="36" />
        <span class="text-sm font-semibold tracking-wide text-wine-800 dark:text-wine-100">{{ brand?.short }}</span>
      </div>
      <div class="flex items-center gap-1.5">
        <button class="grid h-10 w-10 place-items-center rounded-full text-wine-800 hover:bg-wine-50 dark:text-wine-100 dark:hover:bg-night-line"
          :aria-label="isDark ? 'Светлая тема' : 'Тёмная тема'" @click="toggle"><Icon :name="isDark ? 'sun' : 'moon'" /></button>
        <RouterLink v-if="isStaff" to="/admin" class="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-wine-700 px-3 text-sm font-semibold text-white active:scale-[.97] dark:bg-wine-600">
          <Icon name="settings" :size="16" />Управление
        </RouterLink>
      </div>
    </header>

    <!-- Первый экран -->
    <section class="relative overflow-hidden rounded-4xl bg-gradient-to-br from-wine-800 via-wine-700 to-wine-900 px-6 pb-7 pt-8 text-white shadow-lift sm:px-10 sm:py-12">
      <div class="pointer-events-none absolute -right-16 -top-16 h-64 w-64 rounded-full bg-wine-400/25 blur-3xl" />
      <div class="pointer-events-none absolute -bottom-24 left-10 h-56 w-56 rounded-full bg-wine-300/10 blur-3xl" />
      <p v-if="price?.arrival_date" class="relative mb-4 inline-flex items-center gap-2 rounded-full bg-white/12 px-3.5 py-1.5 text-xs font-bold uppercase tracking-[.14em] ring-1 ring-white/20">
        <Icon name="sparkle" :size="14" />Новое поступление — {{ dayMonth(price.arrival_date) }}
      </p>
      <h1 class="relative font-serif text-4xl font-bold leading-[1.05] sm:text-6xl">{{ info.info?.title ?? 'Актуальный прайс' }}</h1>
      <p class="relative mt-2 text-lg text-wine-100 sm:text-xl">
        {{ brand?.name }}<span v-if="brand?.tagline" class="text-wine-200/80"> · {{ brand.tagline }}</span>
      </p>
      <p v-if="price?.published_at" class="relative mt-4 text-sm text-wine-100/80">
        Обновлено {{ dateTime(price.published_at) }} · {{ price.items }} {{ plural(price.items, 'позиция', 'позиции', 'позиций') }}
      </p>
      <p v-else-if="info.loaded" class="relative mt-4 text-sm text-wine-100/80">Прайс готовится к публикации</p>

      <form ref="searchBox" class="relative mt-6 flex items-center gap-2 rounded-2xl bg-white p-1.5 shadow-lg dark:bg-night-card" role="search" @submit.prevent="search">
        <Icon name="search" class="ml-3 shrink-0 text-wine-400" />
        <input v-model="q" type="search" enterkeyhint="search" :placeholder="brand?.search_hint || 'Поиск'"
          class="h-11 w-full min-w-0 bg-transparent text-ink outline-none placeholder:text-ink-soft/60 dark:text-white" aria-label="Поиск по ассортименту"
          autocomplete="off" @focus="onFocus" @input="suggest = true" />
        <button class="btn-primary h-11 shrink-0 px-4 text-sm">Найти</button>
      </form>
      <SearchSuggest :q="q" :open="suggest" :anchor="searchBox" @all="search" @close="suggest = false" />
      <BotLinks class="relative mt-4" />
    </section>

    <!-- Предзаказ: виден, только пока открыт -->
    <RouterLink v-if="preorder.open" to="/preorder"
      class="card mt-4 flex items-center gap-4 p-4 ring-1 ring-wine-200 transition hover:shadow-lift active:scale-[.99] dark:ring-wine-900">
      <span class="grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-wine-700 text-white"><Icon name="calendar" /></span>
      <span class="min-w-0 flex-1 leading-snug">
        <span class="block font-semibold">Идёт предзаказ</span>
        <span class="block text-sm muted">{{ preorder.closes_at ? `Принимаем ${closesText(preorder.closes_at)}` : 'Весь каталог' }}<template v-if="preorder.items"> · {{ preorder.items }} {{ plural(preorder.items, 'позиция', 'позиции', 'позиций') }}</template></span>
      </span>
      <Icon name="chevron" class="shrink-0 muted" />
    </RouterLink>

    <AccessBanner class="mt-4" />
    <p v-if="error" class="mt-4 rounded-2xl bg-wine-50 p-4 text-sm text-wine-800 dark:bg-night-card dark:text-wine-100">Не удалось загрузить данные: {{ error }}</p>

    <!-- Категории -->
    <section v-if="info.rootCategories.length" class="mt-8">
      <div class="mb-3 flex items-end justify-between">
        <h2 class="h-serif text-2xl">Категории</h2>
        <RouterLink to="/catalog" class="text-sm font-semibold text-wine-700 dark:text-wine-300">Все</RouterLink>
      </div>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
        <RouterLink v-for="c in info.rootCategories" :key="c.id" :to="{ path: '/catalog', query: { category: c.id } }"
          class="card group flex items-center gap-3 p-3 transition hover:shadow-lift active:scale-[.98]">
          <span class="grid h-12 w-12 shrink-0 place-items-center overflow-hidden rounded-2xl bg-wine-50 text-wine-600 dark:bg-night-line dark:text-wine-300">
            <img v-if="c.icon" :src="c.icon" alt="" class="h-full w-full object-cover" loading="lazy" />
            <Icon v-else :name="itemIcon" />
          </span>
          <span class="min-w-0">
            <span class="block truncate text-sm font-semibold">{{ c.name }}</span>
            <span class="text-xs muted">{{ c.count }} {{ plural(c.count, 'позиция', 'позиции', 'позиций') }}</span>
          </span>
        </RouterLink>
      </div>
    </section>

    <RouterLink to="/catalog" class="btn-primary mt-8 w-full text-base">
      Открыть весь каталог<Icon name="chevron" :size="18" />
    </RouterLink>

    <p v-if="brand?.order_note" class="mt-6 text-center text-xs muted">{{ brand.order_note }}</p>
  </main>
</template>
