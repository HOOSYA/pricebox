<script setup lang="ts">
// «Фото из другой карточки»: найти уже сфотографированную карточку и поставить её главное фото этой
// (или выбранным) — без повторной съёмки и загрузки: сервер берёт те же файлы.
import { ref, watch } from 'vue'
import { adminApi } from '@/api/admin'
import BottomSheet from '@/components/BottomSheet.vue'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ open: boolean; to: number[]; hint?: string }>()
const emit = defineEmits<{ close: []; done: [ids: number[]] }>()

interface Row { id: number; title: string; image: { thumb: string } | null }
const q = ref('')
const rows = ref<Row[]>([])
const loading = ref(false)
const busy = ref(0)
const error = ref('')

async function load() {
  loading.value = true; error.value = ''
  try {
    const r = await adminApi<{ items: Row[] }>('/admin/catalog/products', { query: { q: q.value.trim() || undefined, state: 'photo', limit: 60 } })
    rows.value = r.items.filter((x) => !props.to.includes(x.id))
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
let t: number | undefined
watch(q, () => { clearTimeout(t); t = window.setTimeout(load, 300) })
watch(() => props.open, (o) => { if (o) { q.value = props.hint || ''; load() } })

async function pick(r: Row) {
  busy.value = r.id; error.value = ''
  try {
    const res = await adminApi<{ ids: number[] }>('/admin/catalog/images/copy', { method: 'POST', body: { from_id: r.id, to_ids: props.to } })
    emit('done', res.ids)
    emit('close')
  } catch (e) { error.value = (e as Error).message } finally { busy.value = 0 }
}
</script>

<template>
  <BottomSheet :open="open" :title="to.length > 1 ? `Фото для ${to.length} карточек` : 'Фото из другой карточки'" @close="emit('close')">
    <div data-sheet-pin class="relative">
      <Icon name="search" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-wine-400" :size="18" />
      <input v-model="q" type="search" class="input pl-10" placeholder="Название или сорт" autocomplete="off" enterkeyhint="search" />
    </div>
    <p v-if="error" class="mt-3 rounded-2xl bg-wine-50 p-3 text-sm font-medium text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>
    <div class="mt-3 grid grid-cols-3 gap-2 pb-2">
      <button v-for="r in rows" :key="r.id" type="button" class="group text-left disabled:opacity-60" :disabled="!!busy" @click="pick(r)">
        <span class="relative block aspect-[4/5] overflow-hidden rounded-2xl bg-wine-50 dark:bg-night-line">
          <img v-if="r.image" :src="r.image.thumb" alt="" loading="lazy" class="absolute inset-0 h-full w-full object-cover transition group-active:scale-[.97]" />
          <span v-if="busy === r.id" class="absolute inset-0 grid place-items-center bg-black/30"><span class="h-6 w-6 animate-spin rounded-full border-2 border-white/40 border-t-white" /></span>
        </span>
        <span class="mt-1 line-clamp-2 block text-[11px] font-medium leading-tight">{{ r.title }}</span>
      </button>
    </div>
    <p v-if="!loading && !rows.length" class="py-8 text-center text-sm muted">Карточек с фото не нашлось</p>
  </BottomSheet>
</template>
