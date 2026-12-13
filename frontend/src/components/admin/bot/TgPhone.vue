<script setup lang="ts">
// Превью «как в Telegram»: чат с сообщением и кнопками под ним либо профиль бота до нажатия «Старт».
export interface PBtn { id?: string; text: string; fixed?: boolean }
export interface PMsg { html: string; kb?: PBtn[][]; note?: string }
defineProps<{
  name: string
  logo?: string | null
  messages?: PMsg[]
  selected?: string | null
  profile?: { about: string; short: string; menuButton: string; commands: { c: string; d: string }[] } | null
}>()
const emit = defineEmits<{ pick: [string] }>()
const nl = (t: string) => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\n/g, '<br>')
</script>

<template>
  <div class="mx-auto w-full max-w-[340px] overflow-hidden rounded-[2rem] border-[6px] border-ink/90 bg-ink/90 shadow-lift dark:border-black">
    <!-- шапка чата -->
    <div class="flex items-center gap-2.5 bg-white px-3 py-2 dark:bg-[#212d3b]">
      <span class="grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-full bg-wine-700 text-sm font-semibold text-white">
        <img v-if="logo" :src="logo" alt="" class="h-full w-full object-cover" /><template v-else>{{ (name || 'Б').slice(0, 1) }}</template>
      </span>
      <div class="min-w-0 leading-tight">
        <p class="truncate text-sm font-semibold text-ink dark:text-white">{{ name }}</p>
        <p class="text-xs text-sky-600 dark:text-sky-300">бот</p>
      </div>
    </div>

    <div class="tg-bg flex min-h-[460px] flex-col justify-end gap-2 px-2.5 py-3">
      <!-- профиль бота: экран до «Старт» -->
      <template v-if="profile">
        <div class="mx-auto mb-auto mt-6 w-[88%] rounded-2xl bg-white/95 p-4 text-center text-[13px] leading-snug text-ink shadow-sm dark:bg-[#182533] dark:text-white">
          <p class="font-semibold">Что умеет этот бот?</p>
          <p class="mt-2 text-left" v-html="nl(profile.about)" />
        </div>
        <div class="rounded-2xl bg-white/95 p-3 text-[13px] text-ink shadow-sm dark:bg-[#182533] dark:text-white">
          <p class="text-[11px] font-semibold uppercase tracking-wide text-sky-600 dark:text-sky-300">О боте · в профиле</p>
          <p class="mt-1">{{ profile.short }}</p>
        </div>
        <div class="rounded-2xl bg-white/95 py-1 text-[13px] text-ink shadow-sm dark:bg-[#182533] dark:text-white">
          <div v-for="c in profile.commands" :key="c.c" class="flex gap-2 px-3 py-1.5"><span class="font-medium text-sky-700 dark:text-sky-300">/{{ c.c }}</span><span class="truncate opacity-80">{{ c.d }}</span></div>
        </div>
      </template>

      <!-- сообщения -->
      <template v-for="(m, i) in messages ?? []" :key="i">
        <p v-if="m.note" class="mx-auto rounded-full bg-black/20 px-2.5 py-0.5 text-[11px] text-white">{{ m.note }}</p>
        <div class="w-[88%]">
          <div class="relative rounded-2xl rounded-bl-md bg-white px-3 pb-1.5 pt-2 text-[14px] leading-snug text-ink shadow-sm dark:bg-[#182533] dark:text-white">
            <div class="tg-msg break-words" v-html="m.html" />
            <span class="float-right ml-2 mt-1 text-[11px] text-ink-soft/70 dark:text-white/40">12:00</span>
            <span class="clear-both block" />
          </div>
          <div v-if="m.kb?.length" class="mt-1 space-y-1">
            <div v-for="(row, ri) in m.kb" :key="ri" class="flex gap-1">
              <button v-for="(b, bi) in row" :key="bi" type="button"
                class="min-w-0 flex-1 truncate rounded-xl px-2 py-2 text-[13px] font-medium text-white backdrop-blur transition"
                :class="[b.id && selected === b.id ? 'bg-wine-700 ring-2 ring-white' : 'bg-black/25 hover:bg-black/35', b.fixed || !b.id ? 'cursor-default' : '']"
                @click="b.id && !b.fixed && emit('pick', b.id)">{{ b.text || ' ' }}</button>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- поле ввода -->
    <div class="flex items-center gap-2 bg-white px-2.5 py-2 dark:bg-[#212d3b]">
      <span v-if="profile" class="shrink-0 rounded-xl bg-sky-500 px-2.5 py-1 text-xs font-semibold text-white">{{ profile.menuButton || 'Меню' }}</span>
      <span v-else class="shrink-0 rounded-xl bg-sky-500 px-2.5 py-1 text-xs font-semibold text-white">≡</span>
      <span class="flex-1 text-sm text-ink-soft/60 dark:text-white/40">Сообщение</span>
    </div>
  </div>
</template>

<style>
/* без scoped: правило для тёмной темы должно касаться только фона чата в превью */
.tg-bg { background: linear-gradient(160deg, #b9d3a8 0%, #8fbf9a 45%, #7fb0a9 100%); }
.dark .tg-bg { background: linear-gradient(160deg, #0e1621 0%, #13212f 100%); }
.tg-msg code { font-family: ui-monospace, monospace; font-size: 0.9em; color: #c0392b; }
</style>
