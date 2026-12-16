<script setup lang="ts">
// Предзаказ: тот же каталог, но по всем карточкам и со своей корзиной (отдельный компонент — чтобы
// при переключении «Прайс / Предзаказ» страница создавалась заново, а не переиспользовалась)
import CatalogPage from './CatalogPage.vue'
</script>

<template>
  <CatalogPage mode="preorder" />
</template>
