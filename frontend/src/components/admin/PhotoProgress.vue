<script setup lang="ts">
// Загрузка фото на плитке: тонкая шкала снизу и процент. Нет сети — значок (повторим сами), ошибка — «Повторить».
import { computed } from 'vue'
import { dropPhotoJob, retryPhotoJob, type PhotoJob } from '@/composables/photoQueue'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ job: PhotoJob }>()
const pct = computed(() => (props.job.state === 'proc' ? 100 : props.job.pct))
</script>

<template>
  <div class="absolute inset-0 z-[5]" :class="job.state === 'fail' ? 'bg-black/45' : 'pointer-events-none bg-black/15'" @click.prevent.stop>
    <span class="absolute left-2 top-2 inline-flex h-6 items-center gap-1 rounded-full px-2 text-[11px] font-bold tabular-nums text-white shadow"
      :class="job.state === 'fail' ? 'bg-red-600' : job.state === 'retry' ? 'bg-amber-500' : 'bg-black/60'">
      <Icon v-if="job.state === 'retry'" name="wifi-off" :size="12" />
      <Icon v-else-if="job.state === 'fail'" name="alert" :size="12" />
      <template v-else>{{ pct }}%</template>
    </span>
    <div v-if="job.state === 'fail'" class="absolute inset-x-2 bottom-3 flex gap-1.5">
      <button type="button" class="flex h-9 flex-1 items-center justify-center gap-1 rounded-xl bg-white text-xs font-bold text-wine-800 shadow"
        :title="job.error" @click.prevent.stop="retryPhotoJob(job)"><Icon name="refresh" :size="14" />Повторить</button>
      <button type="button" class="grid h-9 w-9 place-items-center rounded-xl bg-white/90 text-stone-700 shadow" aria-label="Убрать фото из очереди"
        @click.prevent.stop="dropPhotoJob(job)"><Icon name="x" :size="14" /></button>
    </div>
    <span v-else class="absolute inset-x-0 bottom-0 h-1 bg-white/30">
      <span class="block h-full transition-[width] duration-300" :class="[job.state === 'retry' ? 'bg-amber-400' : 'bg-white', job.state === 'proc' ? 'animate-pulse' : '']" :style="{ width: pct + '%' }" />
    </span>
  </div>
</template>
