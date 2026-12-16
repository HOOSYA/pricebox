<script setup lang="ts">
// Выбор фото для карточек: камера или галерея, уменьшение на устройстве и кадр 4:5 по выбранной точке.
// Одно фото — показываем кадр; несколько — загружаются по центру. Результат — событие pick(files, fx, fy).
import { computed, reactive, ref } from 'vue'
import BottomSheet from '@/components/BottomSheet.vue'

const props = defineProps<{ title?: string; busy?: boolean; multiple?: boolean }>()
const emit = defineEmits<{ pick: [files: File[], fx: number, fy: number] }>()

const fileInput = ref<HTMLInputElement | null>(null)
const cameraInput = ref<HTMLInputElement | null>(null)
const error = ref('')
defineExpose({ gallery: () => fileInput.value?.click(), camera: () => cameraInput.value?.click() })

// Фото с камеры телефона (5–10 МБ) уменьшаем до 2400 px прямо на устройстве: быстрее по мобильному интернету
async function shrink(file: File): Promise<File> {
  const MAX = 2400
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' } as ImageBitmapOptions)
    const k = Math.min(1, MAX / Math.max(bmp.width, bmp.height))
    if (k === 1 && file.size < 2_000_000 && /jpe?g|png|webp/.test(file.type)) { bmp.close(); return file }
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    bmp.close()
    const blob = await new Promise<Blob | null>((res) => c.toBlob(res, 'image/jpeg', 0.88))
    return blob ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' }) : file
  } catch { return file }
}

const pending = ref<{ file: File; url: string; w: number; h: number } | null>(null)
const focus = reactive({ x: 0.5, y: 0.5 })
async function onFiles(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files ?? [])
  ;(e.target as HTMLInputElement).value = ''
  error.value = ''
  if (!files.length) return
  if (files.length > 1) return emit('pick', await Promise.all(files.map(shrink)), 0.5, 0.5)
  const url = URL.createObjectURL(files[0])
  const img = new Image()
  img.onload = () => { pending.value = { file: files[0], url, w: img.naturalWidth, h: img.naturalHeight }; focus.x = 0.5; focus.y = 0.5 }
  img.onerror = () => { error.value = 'Не удалось открыть файл как изображение'; URL.revokeObjectURL(url) }
  img.src = url
}
// Рамка 4:5 в долях от картинки
const frame = computed(() => {
  const pnd = pending.value
  if (!pnd) return null
  const fw = pnd.w * 5 / 4 <= pnd.h ? 1 : (pnd.h * 4 / 5) / pnd.w
  const fh = pnd.w * 5 / 4 <= pnd.h ? (pnd.w * 5 / 4) / pnd.h : 1
  const left = Math.min(Math.max(focus.x - fw / 2, 0), 1 - fw)
  const top = Math.min(Math.max(focus.y - fh / 2, 0), 1 - fh)
  return { left, top, fw, fh }
})
function setFocus(ev: MouseEvent | TouchEvent) {
  const el = ev.currentTarget as HTMLElement
  const r = el.getBoundingClientRect()
  const pt = 'touches' in ev ? ev.touches[0] : ev
  focus.x = Math.min(Math.max((pt.clientX - r.left) / r.width, 0), 1)
  focus.y = Math.min(Math.max((pt.clientY - r.top) / r.height, 0), 1)
}
async function confirm() {
  const pnd = pending.value!
  pending.value = null
  emit('pick', [await shrink(pnd.file)], focus.x, focus.y)
  URL.revokeObjectURL(pnd.url)
}
function cancel() { if (pending.value) URL.revokeObjectURL(pending.value.url); pending.value = null }
</script>

<template>
  <input ref="fileInput" type="file" accept="image/jpeg,image/png,image/webp,image/heic" :multiple="props.multiple !== false" class="hidden" @change="onFiles" />
  <input ref="cameraInput" type="file" accept="image/*" capture="environment" class="hidden" @change="onFiles" />
  <p v-if="error" class="mt-2 text-sm text-red-700 dark:text-red-300">{{ error }}</p>
  <BottomSheet :open="!!pending" :title="props.title || 'Кадр для карточки'" wide @close="cancel">
    <p class="mb-3 text-sm muted">Нажмите на главное в кадре — рамка 4:5 сдвинется к этой точке. Так фото будет выглядеть в каталоге.</p>
    <slot />
    <div v-if="pending && frame" class="relative mx-auto w-fit max-w-full touch-none select-none overflow-hidden rounded-2xl" @click="setFocus" @touchstart.prevent="setFocus" @touchmove.prevent="setFocus">
      <img :src="pending.url" alt="" class="block max-h-[55dvh] max-w-full" draggable="false" />
      <div class="pointer-events-none absolute border-2 border-white shadow-[0_0_0_9999px_rgba(20,11,14,.55)]"
        :style="{ left: frame.left * 100 + '%', top: frame.top * 100 + '%', width: frame.fw * 100 + '%', height: frame.fh * 100 + '%' }" />
    </div>
    <div class="mt-4 flex gap-2">
      <button class="btn-ghost flex-1" @click="cancel">Отмена</button>
      <button class="btn-primary flex-1" :disabled="props.busy" @click="confirm">Загрузить</button>
    </div>
  </BottomSheet>
</template>
