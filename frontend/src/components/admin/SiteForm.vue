<script setup lang="ts">
// Адрес сайта: домен и HTTPS. Сертификат — Let's Encrypt (выпускается и продлевается сам) или свой
// (например, wildcard компании на поддомен): загружается файлами, продлевается загрузкой нового.
import { computed, onMounted, reactive, ref } from 'vue'
import { adminApi } from '@/api/admin'
import { dayMonth } from '@/api/format'
import Icon from '@/components/Icon.vue'

type Mode = 'off' | 'auto' | 'own'
interface Site { proxy: boolean; domain: string; https: boolean; mode: 'auto' | 'own'; public_url: string; cert_until: string | null; own_cert: boolean; own_until: string | null }
const s = ref<Site | null>(null)
const domain = ref('')
const pick = ref<Mode>('off')
const files = reactive({ cert: '', key: '', certName: '', keyName: '' })
const busy = ref<'' | 'domain' | 'https'>('')
const err = ref('')
const ok = ref('')

const cur = computed<Mode>(() => (!s.value?.https ? 'off' : s.value.mode))
function set(v: Site) {
  s.value = v; domain.value = v.domain; pick.value = cur.value
  Object.assign(files, { cert: '', key: '', certName: '', keyName: '' })
}
onMounted(async () => { try { set(await adminApi<Site>('/admin/site')) } catch (e) { err.value = (e as Error).message } })

const changed = computed(() => !!s.value && domain.value.trim().toLowerCase() !== s.value.domain)
const days = (iso: string | null) => (iso ? Math.floor((new Date(iso).getTime() - Date.now()) / 864e5) : 0)
const date = (iso: string) => `${dayMonth(iso.slice(0, 10))} ${iso.slice(0, 4)}`

async function put(body: object, what: 'domain' | 'https', msg: string) {
  busy.value = what; err.value = ''; ok.value = ''
  try { set(await adminApi<Site>('/admin/site', { method: 'PUT', body: { domain: domain.value.trim(), ...body } })); ok.value = msg }
  catch (e) { err.value = (e as Error).message } finally { busy.value = '' }
}
const saveDomain = () => put({ https: s.value!.https && !!domain.value.trim(), mode: s.value!.mode }, 'domain', 'Адрес сохранён')
const applyMode = () => pick.value === 'off'
  ? put({ https: false, mode: s.value!.mode }, 'https', 'HTTPS выключен')
  : pick.value === 'auto'
    ? put({ https: true, mode: 'auto' }, 'https', 'Сертификат выпущен — сайт работает по HTTPS')
    : put({ https: true, mode: 'own', cert: files.cert, key: files.key }, 'https', 'Сертификат установлен — сайт работает по HTTPS')

async function readFile(e: Event, kind: 'cert' | 'key') {
  const f = (e.target as HTMLInputElement).files?.[0]
  if (!f) return
  files[kind] = await f.text(); files[kind === 'cert' ? 'certName' : 'keyName'] = f.name
}
// Кнопка «Применить» активна, когда выбор отличается от текущего или загружены новые файлы
const canApply = computed(() => !busy.value && !!s.value?.domain && !changed.value && (
  pick.value === 'own' ? (files.cert && files.key) || (cur.value !== 'own' && s.value.own_cert) : pick.value !== cur.value))
const OPTIONS: { v: Mode; t: string; d: string }[] = [
  { v: 'off', t: 'Выключен', d: 'Сайт по HTTP' },
  { v: 'auto', t: "Let's Encrypt", d: 'Бесплатный, выпускается и продлевается автоматически' },
  { v: 'own', t: 'Свой сертификат', d: 'Например, сертификат компании на *.ваш-домен — для поддомена' },
]
</script>

<template>
  <div v-if="s" class="grid gap-4">
    <section class="card p-5">
      <p class="text-sm muted">Сайт открывается по адресу</p>
      <a :href="s.public_url" target="_blank" class="mt-1 flex items-center gap-2 break-all text-lg font-semibold text-wine-700 dark:text-wine-300">
        <Icon :name="s.https ? 'check' : 'globe'" :size="18" class="shrink-0" :class="s.https ? 'text-emerald-600' : ''" />{{ s.public_url }}</a>
      <p class="mt-1 text-xs muted">По этому адресу — ссылки в письмах, ботах и приглашениях.</p>
    </section>

    <template v-if="s.proxy">
      <section class="card p-5">
        <label class="block text-sm font-semibold">Домен
          <input v-model="domain" class="input mt-1 h-11" placeholder="price.mycompany.ru" autocapitalize="off" spellcheck="false" :disabled="!!busy" />
        </label>
        <p class="mt-1.5 text-xs muted">Можно поддомен вашего сайта. A-запись у регистратора должна указывать на IP этого сервера.</p>
        <button v-if="changed" class="btn-primary mt-3 h-11" :disabled="!!busy" @click="saveDomain">{{ busy === 'domain' ? 'Проверяем домен…' : 'Сохранить адрес' }}</button>
      </section>

      <section class="card p-5">
        <p class="font-semibold">HTTPS</p>
        <p v-if="!s.domain || changed" class="mt-1 text-sm muted">{{ !s.domain ? 'Сначала укажите домен.' : 'Сначала сохраните адрес.' }}</p>
        <div class="mt-3 grid gap-2" :class="!s.domain || changed ? 'pointer-events-none opacity-50' : ''">
          <button v-for="o in OPTIONS" :key="o.v" type="button" class="flex w-full items-start gap-3 rounded-2xl border-2 p-3.5 text-left transition"
            :class="pick === o.v ? 'border-wine-700 bg-wine-50/60 dark:border-wine-500 dark:bg-night-line/40' : 'border-wine-100 dark:border-night-line'"
            :disabled="!!busy" @click="pick = o.v">
            <span class="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border-2" :class="pick === o.v ? 'border-wine-700 dark:border-wine-400' : 'border-wine-200'">
              <span v-if="pick === o.v" class="h-2.5 w-2.5 rounded-full bg-wine-700 dark:bg-wine-400" /></span>
            <span class="min-w-0"><b class="block text-sm">{{ o.t }}<span v-if="cur === o.v" class="ml-1.5 font-normal text-emerald-700 dark:text-emerald-300">· сейчас</span></b>
              <span class="mt-0.5 block text-xs muted">{{ o.d }}</span></span>
          </button>
        </div>

        <!-- Свой сертификат: файлы -->
        <div v-if="pick === 'own' && s.domain && !changed" class="mt-3 grid gap-2 sm:grid-cols-2">
          <label class="flex cursor-pointer items-center gap-2 rounded-2xl border border-dashed border-wine-200 p-3 text-sm dark:border-night-line">
            <Icon name="clip" :size="18" class="shrink-0 muted" />
            <span class="min-w-0"><b class="block">Сертификат</b><span class="block truncate text-xs muted">{{ files.certName || '.crt / .pem, с цепочкой' }}</span></span>
            <input type="file" accept=".crt,.pem,.cer,.txt" class="hidden" @change="readFile($event, 'cert')" />
          </label>
          <label class="flex cursor-pointer items-center gap-2 rounded-2xl border border-dashed border-wine-200 p-3 text-sm dark:border-night-line">
            <Icon name="clip" :size="18" class="shrink-0 muted" />
            <span class="min-w-0"><b class="block">Закрытый ключ</b><span class="block truncate text-xs muted">{{ files.keyName || '.key, без пароля' }}</span></span>
            <input type="file" accept=".key,.pem,.txt" class="hidden" @change="readFile($event, 'key')" />
          </label>
          <p class="text-xs muted sm:col-span-2">Файлы выдаёт центр сертификации или ваш администратор. Ключ хранится на сервере в зашифрованном виде.
            <template v-if="s.own_cert && s.own_until && cur !== 'own'"> Загруженный ранее — до {{ date(s.own_until) }}.</template></p>
        </div>

        <button v-if="canApply" class="btn-primary mt-4 h-11 w-full sm:w-auto" @click="applyMode">
          {{ pick === 'off' ? 'Выключить HTTPS' : pick === 'auto' ? 'Выпустить сертификат' : files.cert ? 'Установить сертификат' : 'Включить' }}</button>

        <p v-if="busy === 'https'" class="mt-3 text-sm muted">{{ pick === 'auto' ? 'Выпускаем сертификат — до полутора минут…' : 'Применяем…' }}</p>
        <template v-else-if="s.https && pick === cur && !files.cert">
          <p v-if="s.cert_until && s.mode === 'auto'" class="mt-3 text-sm">Сертификат до {{ date(s.cert_until) }}, продлится сам за месяц до срока.</p>
          <p v-else-if="s.cert_until && days(s.cert_until) > 30" class="mt-3 text-sm">Свой сертификат до {{ date(s.cert_until) }}. Продлевать — загрузкой нового.</p>
          <p v-else-if="s.cert_until" class="mt-3 rounded-xl bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-900/20 dark:text-amber-200">
            Сертификат заканчивается {{ date(s.cert_until) }} — загрузите новый, иначе сайт перестанет открываться по HTTPS.</p>
          <p v-else class="mt-3 text-sm text-amber-700 dark:text-amber-300">HTTPS включён, но сертификат сейчас не отвечает — проверьте, что открыт порт 443.</p>
        </template>
        <p v-else-if="!s.https && pick === 'off' && s.domain && !changed" class="mt-3 text-sm muted">Без HTTPS не работают вход через Telegram и мини-приложения, браузер помечает сайт «Не защищено».</p>
      </section>
    </template>
    <section v-else class="card p-5 text-sm muted">
      HTTPS для этого сайта настроен на внешнем сервере (реверс-прокси) — здесь его менять не нужно.
    </section>

    <p v-if="ok" class="text-sm font-medium text-emerald-700 dark:text-emerald-300">{{ ok }}</p>
    <p v-if="err" class="text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
  </div>
  <p v-else-if="err" class="card p-5 text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
</template>
