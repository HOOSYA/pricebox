<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

// Внутри управления — ссылка на панель, в магазине — на главную
const route = useRoute()
const admin = computed(() => route.path.startsWith('/admin'))
</script>

<template>
  <component :is="admin ? 'div' : 'main'" class="mx-auto max-w-md px-4 text-center" :class="admin ? 'pt-12' : 'pt-safe pb-nav pt-20'">
    <h1 class="h-serif text-5xl">404</h1>
    <p class="mt-2 muted">Такой страницы нет — возможно, ссылка устарела</p>
    <RouterLink :to="admin ? '/admin' : '/'" class="btn-primary mt-6">{{ admin ? 'В управление' : 'На главную' }}</RouterLink>
  </component>
</template>
