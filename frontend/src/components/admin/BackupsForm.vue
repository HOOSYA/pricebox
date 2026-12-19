<script setup lang="ts">
// Настройки → «Резервные копии»: список копий, копия сейчас, восстановление (владелец и разработчик)
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { adminApi } from '@/api/admin'
import Icon from '@/components/Icon.vue'
import SlideOver from '@/components/SlideOver.vue'

interface Item { name: string; size: number; mtime: number; kind: 'auto' | 'manual' | 'safety' | 'other' }
interface State {
  available: boolean; alive?: boolean; busy?: string | null; schedule?: string; keep?: { auto: number; files: number }
  env_saved?: boolean; migrate_pending?: boolean
  last?: { action: string; ok: boolean; message: string; at: string; id: string } | null
  items?: Item[]; files?: { name: string; size: number; mtime: number }[]
}
const st = ref<State | null>(null)
const err = ref('')
const busy = ref(false)
const waitId = ref('')
let timer = 0

async function load() {
  try { st.value = await adminApi<State>('/admin/backups') } catch (e) { err.value = (e as Error).message }
  if (waitId.value && st.value?.last?.id === waitId.value && !st.value.busy) waitId.value = ''
}
onMounted(() => { load(); timer = window.setInterval(load, 4000) })
onBeforeUnmount(() => clearInterval(timer))

const KIND: Record<Item['kind'], { l: string; cls: string }> = {
  auto: { l: 'ежедневная', cls: 'bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100' },
  manual: { l: 'вручную', cls: 'bg-sky-50 text-sky-800 dark:bg-sky-900/30 dark:text-sky-200' },
  safety: { l: 'перед восстановлением', cls: 'bg-amber-50 text-amber-800 dark:bg-amber-900/30 dark:text-amber-200' },
  other: { l: 'служебная', cls: 'bg-wine-50 text-wine-800 dark:bg-night-line dark:text-wine-100' },
}
const when = (t: number) => new Date(t * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })
const size = (b: number) => (b > 1 << 20 ? `${(b / (1 << 20)).toFixed(1)} МБ` : `${Math.max(1, Math.round(b / 1024))} КБ`)
const working = computed(() => !!st.value?.busy || !!waitId.value)
const lastFiles = computed(() => st.value?.files?.[0])

async function runNow(files: boolean) {
  busy.value = true; err.value = ''
  try { waitId.value = (await adminApi<{ id: string }>('/admin/backups/run', { method: 'POST', body: { files } })).id; await load() }
  catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}

// восстановление
const pick = ref<Item | null>(null)
const form = ref({ password: '', confirm: '', files: false })
const rErr = ref('')
function openRestore(i: Item) { pick.value = i; form.value = { password: '', confirm: '', files: false }; rErr.value = '' }
async function restore() {
  if (!pick.value) return
  busy.value = true; rErr.value = ''
  try {
    waitId.value = (await adminApi<{ id: string }>('/admin/backups/restore', { method: 'POST', body: { name: pick.value.name, ...form.value } })).id
    pick.value = null
    await load()
  } catch (e) { rErr.value = (e as Error).message } finally { busy.value = false }
}
</script>

<template>
  <div class="space-y-4">
    <section class="card p-5">
      <div class="flex flex-wrap items-start gap-4">
        <span class="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300"><Icon name="box" /></span>
        <div class="min-w-0 flex-1">
          <p class="font-semibold">Резервные копии</p>
          <p v-if="!st" class="text-sm muted">Загрузка…</p>
          <p v-else-if="!st.available" class="text-sm text-red-700 dark:text-red-300">Сервис копий не запущен на сервере</p>
          <template v-else>
            <p v-if="st.alive" class="flex items-center gap-1.5 text-sm text-emerald-700 dark:text-emerald-400"><span class="h-1.5 w-1.5 rounded-full bg-emerald-500" />Работает · каждый день в {{ st.schedule }} (МСК)</p>
            <p v-else class="text-sm text-amber-700 dark:text-amber-300">Сервис копий давно не отвечал — проверьте сервер</p>
          </template>
        </div>
        <div v-if="st?.available" class="flex flex-wrap gap-2">
          <button class="btn-primary h-10 text-sm" :disabled="busy || working" @click="runNow(false)"><Icon name="plus" :size="16" />Копия сейчас</button>
          <button class="btn-ghost h-10 text-sm" :disabled="busy || working" @click="runNow(true)">Копия с фото</button>
        </div>
      </div>
      <div v-if="working" class="mt-4 flex items-center gap-2 rounded-2xl bg-wine-50 px-4 py-3 text-sm dark:bg-night-line">
        <span class="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-wine-300 border-t-wine-700" />
        {{ st?.busy === 'restore' ? 'Идёт восстановление — сайт может не отвечать несколько секунд' : 'Выполняется…' }}
      </div>
      <p v-else-if="st?.last" class="mt-4 rounded-2xl px-4 py-3 text-sm"
        :class="st.last.ok ? 'bg-emerald-50 text-emerald-900 dark:bg-emerald-900/20 dark:text-emerald-200' : 'bg-red-50 text-red-800 dark:bg-red-900/20 dark:text-red-200'">
        {{ st.last.message }}</p>
      <p v-if="st?.migrate_pending" class="mt-2 text-xs text-amber-700 dark:text-amber-300">После восстановления база обновляется до текущей версии — это займёт до минуты.</p>
      <p v-if="err" class="mt-3 text-sm text-red-700 dark:text-red-300">{{ err }}</p>

      <details class="mt-4 text-sm">
        <summary class="cursor-pointer font-medium text-wine-700 dark:text-wine-300">Что сохраняется</summary>
        <ul class="mt-2 list-disc space-y-1 pl-5 muted">
          <li><b class="text-ink dark:text-wine-50">База целиком</b> — каждый день, хранится {{ st?.keep?.auto ?? 14 }} последних: товары и прайсы, заказы, клиенты, переписка, сотрудники и все настройки.</li>
          <li><b class="text-ink dark:text-wine-50">Фото товаров и файлы прайсов</b> — раз в неделю (по воскресеньям), хранится {{ st?.keep?.files ?? 4 }}<template v-if="lastFiles">; последняя — {{ when(lastFiles.mtime) }}, {{ size(lastFiles.size) }}</template>.</li>
          <li><b class="text-ink dark:text-wine-50">Ключи сервера</b> (пароль базы, ключ шифрования токенов ботов и почты){{ st?.env_saved ? ' — сохранены' : '' }}.</li>
          <li>Код сайта, фото-библиотека цветов и сертификаты HTTPS не копируются — они ставятся заново из поставки.</li>
          <li>Копии лежат на этом же сервере. Для защиты от поломки самого сервера их стоит дополнительно выгружать в другое место.</li>
        </ul>
      </details>
    </section>

    <section v-if="st?.items?.length" class="card overflow-hidden">
      <p class="px-5 pt-5 font-semibold">Копии базы</p>
      <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="i in st.items" :key="i.name" class="flex items-center gap-3 px-5 py-3">
          <div class="min-w-0 flex-1">
            <p class="whitespace-nowrap text-sm font-semibold">{{ when(i.mtime) }}</p>
            <p class="mt-0.5 flex min-w-0 items-center gap-2 text-xs muted">
              <span class="shrink-0 whitespace-nowrap rounded-full px-2 py-0.5 text-[10px] font-semibold" :class="KIND[i.kind].cls">{{ KIND[i.kind].l }}</span>
              <span class="truncate">{{ size(i.size) }}<span class="max-sm:hidden"> · {{ i.name }}</span></span></p>
          </div>
          <button class="btn-ghost h-9 shrink-0 whitespace-nowrap px-3 text-xs" :disabled="working" @click="openRestore(i)">Восстановить</button>
        </li>
      </ul>
    </section>

    <SlideOver :open="!!pick" title="Восстановить из копии" @close="pick = null">
      <form v-if="pick" class="space-y-4 p-5" @submit.prevent="restore">
        <div class="rounded-2xl bg-amber-50 p-4 text-sm text-amber-900 dark:bg-amber-900/20 dark:text-amber-100">
          <p class="font-semibold">База вернётся к состоянию на {{ when(pick.mtime) }}</p>
          <p class="mt-1">Всё, что появилось позже — заказы, клиенты, сообщения, изменения прайса и настроек, — пропадёт из рабочей базы.
            Перед восстановлением автоматически сделается страховочная копия текущей базы: из неё можно вернуться обратно.</p>
          <p class="mt-1">Сотрудникам, вошедшим после этой даты, придётся войти заново.</p>
        </div>
        <label class="flex cursor-pointer items-start gap-3 text-sm">
          <input v-model="form.files" type="checkbox" class="toggle mt-0.5 shrink-0" />
          <span>Вернуть и фото товаров с прайсами из ближайшей копии фото<span class="block text-xs muted">Нужно, только если фото пропали с сервера. Новые фото при этом не удаляются.</span></span>
        </label>
        <label class="block">
          <span class="mb-1 block text-xs font-medium muted">Ваш пароль от админки</span>
          <input v-model="form.password" type="password" autocomplete="current-password" class="input" required />
        </label>
        <label class="block">
          <span class="mb-1 block text-xs font-medium muted">Для подтверждения впишите слово ВОССТАНОВИТЬ</span>
          <input v-model="form.confirm" class="input" autocomplete="off" spellcheck="false" required />
        </label>
        <p v-if="rErr" class="text-sm text-red-700 dark:text-red-300">{{ rErr }}</p>
        <button class="btn-primary w-full bg-red-700 hover:bg-red-800" :disabled="busy || form.confirm.trim().toUpperCase() !== 'ВОССТАНОВИТЬ' || !form.password">Восстановить базу</button>
      </form>
    </SlideOver>
  </div>
</template>
