<script setup lang="ts">
// «Моя организация» в профиле. Нет ИП — можно создать («я — ИП, у меня несколько точек»).
// Владелец: название, люди и их адреса, приглашения ссылкой. Человек на адресе: свои адреса и выход из ИП.
import { computed, onMounted, reactive, ref } from 'vue'
import { api } from '@/api/client'
import { useAuth } from '@/stores/auth'
import type { OrgInfo, OrgMember } from '@/api/types'
import Icon from './Icon.vue'
import BottomSheet from './BottomSheet.vue'

const emit = defineEmits<{ changed: [org: OrgInfo | null] }>()
const auth = useAuth()
const org = ref<OrgInfo | null>(null)
const loaded = ref(false)
const err = ref('')
const busy = ref(false)
const createForm = reactive({ open: false, name: '', inn: '' })
const inviteForm = reactive({ open: false, label: '', all_points: false, point_ids: [] as number[] })
const lastUrl = ref('')
const copied = ref(false)
const editMember = ref<OrgMember | null>(null)
const memberForm = reactive({ all_points: false, point_ids: [] as number[] })
const owner = computed(() => !!org.value?.me?.owner)
const pointTitle = (id: number) => { const p = org.value?.points.find((x) => x.id === id); return p ? p.title || p.address : '' }

function set(o: OrgInfo | null) { org.value = o; emit('changed', o) }
async function load() {
  try { set((await api<{ org: OrgInfo | null }>('/me/org')).org) } catch { /* не критично */ }
  loaded.value = true
}
onMounted(load)
defineExpose({ load })

async function run(fn: () => Promise<{ org: OrgInfo | null }>) {
  busy.value = true; err.value = ''
  try { set((await fn()).org); await auth.refresh() } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
const create = () => run(async () => {
  const r = await api<{ org: OrgInfo }>('/me/org', { method: 'POST', body: { name: createForm.name.trim(), inn: createForm.inn.trim() || null } })
  createForm.open = false
  return r
})
async function invite() {
  busy.value = true; err.value = ''; copied.value = false
  try {
    const r = await api<{ url: string }>('/me/org/invites', { method: 'POST', body: { ...inviteForm } })
    lastUrl.value = r.url
    await load()
  } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
async function copy() {
  try { await navigator.clipboard.writeText(lastUrl.value); copied.value = true } catch { /* нет доступа к буферу */ }
}
const revoke = (id: number) => run(() => api(`/me/org/invites/${id}`, { method: 'DELETE' }))
function openMember(m: OrgMember) {
  editMember.value = m
  Object.assign(memberForm, { all_points: m.all_points, point_ids: [...m.point_ids] })
}
const saveMember = () => run(async () => {
  const r = await api<{ org: OrgInfo }>(`/me/org/members/${editMember.value!.id}`, { method: 'PUT', body: { ...memberForm } })
  editMember.value = null
  return r
})
const dropMember = () => {
  if (!editMember.value || !confirm(`Убрать «${editMember.value.name}» из организации? Его заказы останутся у вас.`)) return
  return run(async () => {
    const r = await api<{ org: OrgInfo }>(`/me/org/members/${editMember.value!.id}`, { method: 'DELETE' })
    editMember.value = null
    return r
  })
}
const leave = () => { if (confirm('Выйти из организации? Ваши заказы останутся у вас и у владельца ИП.')) run(() => api('/me/org/leave', { method: 'POST' })) }
const makeOwner = (m: OrgMember) => {
  if (!confirm(`Передать владение «${m.name}»? Вы останетесь в организации и будете видеть все адреса.`)) return
  return run(() => api<{ org: OrgInfo }>('/me/org/transfer', { method: 'POST', body: { member_id: m.id } }))
}
const dissolveForm = reactive({ open: false, name: '' })
const dissolve = () => {
  if (dissolveForm.name.trim() !== org.value?.name) { err.value = 'Введите название организации'; return }
  return run(async () => {
    const r = await api<{ org: OrgInfo | null }>('/me/org', { method: 'DELETE', body: { confirm_name: dissolveForm.name.trim() } })
    dissolveForm.open = false
    dissolveForm.name = ''
    return r
  })
}
const rename = () => {
  const name = prompt('Название организации', org.value?.name || '')
  if (name && name.trim().length >= 2) run(() => api('/me/org', { method: 'PATCH', body: { name: name.trim(), inn: org.value?.inn } }))
}
function togglePoint(list: number[], id: number) {
  const i = list.indexOf(id)
  i >= 0 ? list.splice(i, 1) : list.push(id)
}
const DAY = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long' })
</script>

<template>
  <section class="card p-5">
    <template v-if="!org">
      <p class="text-sm font-semibold">Организация</p>
      <p v-if="loaded" class="mt-1 text-xs muted">Вы — ИП или юрлицо и у вас несколько магазинов? Создайте организацию: у каждого адреса — свой
        человек и своя переписка по заказам, а вы видите всё.</p>
      <button v-if="!createForm.open" type="button" class="btn-ghost mt-3 h-10 w-full text-sm" @click="createForm.open = true">
        <Icon name="users" :size="18" />Я — ИП, у меня несколько точек</button>
      <form v-else class="mt-3 space-y-2" @submit.prevent="create">
        <input v-model="createForm.name" class="input" maxlength="200" placeholder="Название: ИП Иванов, ООО «Флора»" required minlength="2" />
        <input v-model="createForm.inn" class="input" maxlength="20" inputmode="numeric" placeholder="ИНН (необязательно)" />
        <button class="btn-primary h-11 w-full" :disabled="busy || createForm.name.trim().length < 2">Создать организацию</button>
      </form>
    </template>

    <template v-else>
      <div class="flex items-start gap-2">
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold">{{ org.name }}</p>
          <p class="text-xs muted">{{ org.me?.owner ? 'Вы — владелец' : org.me?.all_points ? 'Вы отвечаете за все адреса' : 'Ваши адреса: ' + (org.me?.point_ids.map(pointTitle).join(', ') || 'пока не назначены') }}<template v-if="org.inn"> · ИНН {{ org.inn }}</template></p>
        </div>
        <button v-if="owner" type="button" class="grid h-9 w-9 place-items-center rounded-full muted hover:bg-wine-50 dark:hover:bg-night-line" aria-label="Переименовать" @click="rename"><Icon name="edit" :size="16" /></button>
      </div>

      <template v-if="org.members">
        <p class="mb-1 mt-4 text-xs font-semibold uppercase tracking-wide muted">Люди</p>
        <ul class="divide-y divide-wine-50 dark:divide-night-line">
          <li v-for="m in org.members" :key="m.id" class="flex items-center gap-2">
            <button type="button" class="flex min-w-0 flex-1 items-center gap-3 py-2.5 text-left" :disabled="!owner || m.role === 'owner'" @click="openMember(m)">
              <Icon name="user" :size="18" class="shrink-0 text-wine-600 dark:text-wine-300" />
              <span class="min-w-0 flex-1">
                <span class="block text-sm font-semibold">{{ m.name }}<span v-if="m.role === 'owner'" class="font-normal muted"> · владелец</span></span>
                <span class="block truncate text-xs muted">{{ m.role === 'owner' || m.all_points ? 'Все адреса' : m.point_ids.map(pointTitle).join(', ') || 'Без адресов' }}</span>
              </span>
              <Icon v-if="owner && m.role !== 'owner'" name="edit" :size="16" class="shrink-0 muted" />
            </button>
            <button v-if="owner && m.role !== 'owner'" type="button" class="shrink-0 text-xs font-semibold text-wine-700 hover:underline dark:text-wine-200" :disabled="busy" @click="makeOwner(m)">Сделать владельцем</button>
          </li>
        </ul>
      </template>

      <template v-if="owner">
        <p class="mb-1 mt-4 text-xs font-semibold uppercase tracking-wide muted">Пригласить человека</p>
        <p v-if="!org.points.length" class="text-xs muted">Сначала добавьте адреса организации ниже — их можно раздать людям.</p>
        <button type="button" class="btn-ghost h-10 w-full text-sm" @click="inviteForm.open = true; lastUrl = ''"><Icon name="plus" :size="18" />Ссылка-приглашение</button>
        <ul v-if="org.invites?.length" class="mt-2 space-y-1 text-xs">
          <li v-for="i in org.invites" :key="i.id" class="flex items-center gap-2">
            <span class="min-w-0 flex-1 truncate muted">{{ i.label || 'Без имени' }} · {{ i.all_points ? 'все адреса' : i.point_ids.map(pointTitle).join(', ') }} · до {{ DAY.format(new Date(i.expires_at)) }}</span>
            <button type="button" class="font-semibold text-wine-700 hover:underline dark:text-wine-200" :disabled="busy" @click="revoke(i.id)">Отозвать</button>
          </li>
        </ul>
        <button type="button" class="btn-ghost mt-4 h-10 w-full text-sm text-wine-700 dark:text-wine-300" :disabled="busy" @click="dissolveForm.open = true"><Icon name="trash" :size="18" />Распустить ИП</button>
      </template>
      <button v-else type="button" class="btn-ghost mt-4 h-10 w-full text-sm" :disabled="busy" @click="leave">Выйти из организации</button>
    </template>
    <p v-if="err" class="mt-2 text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>

    <BottomSheet :open="inviteForm.open" title="Приглашение в организацию" @close="inviteForm.open = false">
      <div class="space-y-3 p-4">
        <template v-if="!lastUrl">
          <input v-model="inviteForm.label" class="input" maxlength="200" placeholder="Кому: например, Ольга — магазин на Мира" />
          <label class="flex min-h-[44px] items-center gap-3 text-sm"><input v-model="inviteForm.all_points" type="checkbox" class="h-5 w-5 accent-wine-700" />Отвечает за все адреса</label>
          <div v-if="!inviteForm.all_points" class="space-y-1">
            <p class="text-xs muted">Адреса этого человека:</p>
            <label v-for="p in org?.points" :key="p.id" class="flex min-h-[40px] items-center gap-3 text-sm">
              <input type="checkbox" class="h-5 w-5 accent-wine-700" :checked="inviteForm.point_ids.includes(p.id)" @change="togglePoint(inviteForm.point_ids, p.id)" />
              <span><b>{{ p.title || p.address }}</b><span v-if="p.title" class="muted"> · {{ p.address }}</span></span>
            </label>
          </div>
          <button class="btn-primary h-12 w-full" :disabled="busy || (!inviteForm.all_points && !inviteForm.point_ids.length)" @click="invite">Создать ссылку</button>
        </template>
        <template v-else>
          <p class="text-sm">Отправьте ссылку человеку — она одноразовая и действует 7 дней. Принять можно существующим или новым аккаунтом.</p>
          <input :value="lastUrl" class="input text-xs" readonly @focus="($event.target as HTMLInputElement).select()" />
          <button class="btn-primary h-12 w-full" @click="copy">{{ copied ? 'Скопировано' : 'Скопировать ссылку' }}</button>
        </template>
        <p v-if="err" class="text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>
      </div>
    </BottomSheet>

    <BottomSheet :open="!!editMember" :title="editMember?.name || ''" @close="editMember = null">
      <div class="space-y-3 p-4">
        <label class="flex min-h-[44px] items-center gap-3 text-sm"><input v-model="memberForm.all_points" type="checkbox" class="h-5 w-5 accent-wine-700" />Отвечает за все адреса</label>
        <div v-if="!memberForm.all_points" class="space-y-1">
          <label v-for="p in org?.points" :key="p.id" class="flex min-h-[40px] items-center gap-3 text-sm">
            <input type="checkbox" class="h-5 w-5 accent-wine-700" :checked="memberForm.point_ids.includes(p.id)" @change="togglePoint(memberForm.point_ids, p.id)" />
            <span><b>{{ p.title || p.address }}</b><span v-if="p.title" class="muted"> · {{ p.address }}</span></span>
          </label>
        </div>
        <button class="btn-primary h-12 w-full" :disabled="busy" @click="saveMember">Сохранить</button>
        <button type="button" class="btn-ghost h-12 w-full text-wine-700 dark:text-wine-300" :disabled="busy" @click="dropMember"><Icon name="trash" :size="18" />Убрать из организации</button>
        <p v-if="err" class="text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>
      </div>
    </BottomSheet>

    <BottomSheet :open="dissolveForm.open" title="Распустить ИП" @close="dissolveForm.open = false">
      <div class="space-y-3 p-4">
        <p class="text-sm muted">Все участники станут обычными клиентами, заказы и переписка у них сохранятся, адреса останутся у владельца. Это действие нельзя отменить.</p>
        <input v-model="dissolveForm.name" class="input" maxlength="200" :placeholder="`Введите название: ${org?.name}`" />
        <button class="btn-primary h-12 w-full" :disabled="busy || !dissolveForm.name.trim()" @click="dissolve">Распустить</button>
        <p v-if="err" class="text-sm text-wine-600 dark:text-wine-300">{{ err }}</p>
      </div>
    </BottomSheet>
  </section>
</template>
