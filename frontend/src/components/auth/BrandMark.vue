<script setup lang="ts">
// Значки способов входа: свои простые формы в фирменных цветах (без чужих логотипов-файлов)
defineProps<{ name: 'telegram' | 'vk' | 'max' | 'email'; size?: number }>()
</script>

<template>
  <span class="grid shrink-0 place-items-center rounded-xl text-white" :style="{ width: `${size ?? 36}px`, height: `${size ?? 36}px` }"
    :class="{ 'bg-[#229ED9]': name === 'telegram', 'bg-[#0077FF]': name === 'vk', 'bg-gradient-to-br from-[#3E8BFF] to-[#8A3FFC]': name === 'max',
              'bg-wine-700': name === 'email' }">
    <svg v-if="name === 'telegram'" viewBox="0 0 24 24" :width="(size ?? 36) * 0.56" :height="(size ?? 36) * 0.56" fill="currentColor" aria-hidden="true">
      <path d="M21.5 4.3 18.3 19.4c-.2 1-.9 1.3-1.8.8l-4.9-3.6-2.4 2.3c-.3.3-.5.5-1 .5l.3-5 9.2-8.3c.4-.4-.1-.6-.6-.2L5.8 13.1 1 11.6c-1-.3-1-1 .2-1.5L20.1 2.8c.9-.3 1.7.2 1.4 1.5z" />
    </svg>
    <span v-else-if="name === 'vk'" class="font-sans font-extrabold tracking-tight" :style="{ fontSize: `${(size ?? 36) * 0.36}px` }">VK</span>
    <span v-else-if="name === 'max'" class="font-sans font-extrabold tracking-tight" :style="{ fontSize: `${(size ?? 36) * 0.3}px` }">MAX</span>
    <svg v-else viewBox="0 0 24 24" :width="(size ?? 36) * 0.5" :height="(size ?? 36) * 0.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M4 6h16v12H4z" /><path d="m4 7 8 6 8-6" />
    </svg>
  </span>
</template>
