<script setup lang="ts">
// Компания: название, логотип, цвет и тексты, которые видят клиенты
import { computed, onMounted, reactive, ref } from 'vue'
import { adminApi } from '@/api/admin'
import type { Brand } from '@/api/types'
import { useInfo } from '@/stores/info'
import { applyBrand } from '@/composables/brand'
import Icon from '@/components/Icon.vue'

const info = useInfo()
const f = reactive<Brand>({ name: '', title: '', short: '', tagline: '', about: '', search_hint: '', order_note: '', accent: '#7A1230', logo: null, phone: '', email: '', address: '' })
const saved = ref('')
const busy = ref(false)
const msg = ref<{ ok?: string; err?: string }>({})
const SWATCHES = ['#7A1230', '#1F4E8C', '#0F6E5A', '#2F7D32', '#B4531F', '#5B3FA8', '#1E293B']

function take(b: Brand) { Object.assign(f, b); saved.value = JSON.stringify(b); if (info.info) info.info.brand = { ...b }; applyBrand(b) }
onMounted(async () => { try { take(await adminApi<Brand>('/admin/company')) } catch (e) { msg.value = { err: (e as Error).message } } })
const dirty = computed(() => saved.value && JSON.stringify(f) !== saved.value)

async function save() {
  busy.value = true; msg.value = {}
  try { take(await adminApi<Brand>('/admin/company', { method: 'PUT', body: { ...f, logo: undefined } })); msg.value = { ok: 'Сохранено' } }
  catch (e) { msg.value = { err: (e as Error).message } } finally { busy.value = false }
}
const file = ref<HTMLInputElement | null>(null)
async function upload(e: Event) {
  const x = (e.target as HTMLInputElement).files?.[0]
  if (!x) return
  const fd = new FormData(); fd.append('file', x)
  busy.value = true; msg.value = {}
  try { take(await adminApi<Brand>('/admin/company/logo', { method: 'POST', body: fd })) }
  catch (er) { msg.value = { err: (er as Error).message } } finally { busy.value = false; if (file.value) file.value.value = '' }
}
async function dropLogo() { take(await adminApi<Brand>('/admin/company/logo', { method: 'DELETE' })) }
// Цвет видно сразу, до сохранения
function pick(c: string) { f.accent = c; applyBrand({ ...f }) }
</script>

<template>
  <section class="card p-5">
    <div class="flex items-center gap-4">
      <button class="group relative shrink-0" :disabled="busy" aria-label="Загрузить логотип" @click="file?.click()">
        <img v-if="f.logo" :src="f.logo" alt="" class="h-20 w-20 rounded-2xl object-contain ring-1 ring-wine-100 dark:ring-night-line" />
        <span v-else class="grid h-20 w-20 place-items-center rounded-2xl bg-wine-700 font-serif text-4xl font-bold text-white">{{ (f.short || f.name || ' ')[0]?.toUpperCase() }}</span>
        <span class="absolute -bottom-1 -right-1 grid h-8 w-8 place-items-center rounded-full bg-white shadow-card dark:bg-night-card"><Icon name="edit" :size="15" /></span>
      </button>
      <input ref="file" type="file" accept="image/png,image/jpeg,image/webp" class="hidden" @change="upload" />
      <div class="min-w-0">
        <p class="font-semibold">Логотип</p>
        <p class="text-sm muted">Квадратный, PNG с прозрачным фоном</p>
        <button v-if="f.logo" class="mt-1 text-xs font-semibold text-wine-700 dark:text-wine-300" @click="dropLogo">Убрать</button>
      </div>
    </div>

    <div class="mt-6 grid gap-4 sm:grid-cols-2">
      <label class="block"><span class="lbl">Название компании</span><input v-model="f.name" class="input h-11" maxlength="200" /></label>
      <label class="block"><span class="lbl">Коротко, для шапки</span><input v-model="f.short" class="input h-11" maxlength="60" :placeholder="f.name" /></label>
      <label class="block"><span class="lbl">Заголовок на главной</span><input v-model="f.title" class="input h-11" maxlength="200" /></label>
      <label class="block"><span class="lbl">Чем занимаетесь</span><input v-model="f.tagline" class="input h-11" maxlength="120" placeholder="оптовые поставки" /></label>
      <label class="block sm:col-span-2"><span class="lbl">Описание для поиска и ссылок</span><input v-model="f.about" class="input h-11" maxlength="300" /></label>
      <label class="block"><span class="lbl">Подсказка в поиске</span><input v-model="f.search_hint" class="input h-11" maxlength="80" /></label>
      <label class="block"><span class="lbl">Внизу главной</span><input v-model="f.order_note" class="input h-11" maxlength="300" /></label>
    </div>

    <p class="lbl mt-6">Фирменный цвет</p>
    <div class="flex flex-wrap items-center gap-2">
      <button v-for="c in SWATCHES" :key="c" class="h-9 w-9 rounded-full ring-offset-2 ring-offset-white dark:ring-offset-night-card" :style="{ background: c }"
        :class="f.accent.toLowerCase() === c.toLowerCase() ? 'ring-2 ring-ink dark:ring-white' : ''" :aria-label="c" @click="pick(c)" />
      <label class="relative grid h-9 w-9 cursor-pointer place-items-center rounded-full border-2 border-dashed border-wine-200 dark:border-night-line" aria-label="Свой цвет">
        <Icon name="plus" :size="16" /><input type="color" :value="f.accent" class="absolute inset-0 cursor-pointer opacity-0" @input="pick(($event.target as HTMLInputElement).value)" />
      </label>
    </div>

    <p class="lbl mt-6">Контакты</p>
    <div class="grid gap-4 sm:grid-cols-3">
      <input v-model="f.phone" class="input h-11" maxlength="40" placeholder="Телефон" inputmode="tel" />
      <input v-model="f.email" class="input h-11" maxlength="254" placeholder="Почта" inputmode="email" />
      <input v-model="f.address" class="input h-11" maxlength="300" placeholder="Адрес склада" />
    </div>

    <div class="mt-6 flex items-center gap-3">
      <button class="btn-primary" :disabled="busy || !dirty || !f.name.trim() || !f.title.trim()" @click="save">Сохранить</button>
      <span v-if="msg.ok && !dirty" class="text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ msg.ok }}</span>
      <span v-if="msg.err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ msg.err }}</span>
    </div>
  </section>
</template>

<style scoped>
.lbl { @apply mb-1 block text-xs font-medium text-ink-soft dark:text-wine-200/70; }
</style>
