<script setup lang="ts">
import { computed } from 'vue'
import { useInfo } from '@/stores/info'

defineProps<{ size?: number }>()
const info = useInfo()
const b = computed(() => info.info?.brand)
const letter = computed(() => (b.value?.short || b.value?.name || ' ').trim()[0]?.toUpperCase() ?? '')
</script>

<template>
  <img v-if="b?.logo" :src="b.logo" alt="" class="shrink-0 rounded-xl object-contain" :style="{ width: `${size ?? 36}px`, height: `${size ?? 36}px` }" />
  <span v-else class="grid shrink-0 place-items-center rounded-xl bg-wine-700 font-serif font-bold text-white"
    :style="{ width: `${size ?? 36}px`, height: `${size ?? 36}px`, fontSize: `${(size ?? 36) * .48}px` }">{{ letter }}</span>
</template>
