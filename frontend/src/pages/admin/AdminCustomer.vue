<script setup lang="ts">
import BackButton from '@/components/BackButton.vue'
import Avatar from '@/components/Avatar.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ACCESS_LABEL, adminApi, can, canManage, PROVIDER_LABEL, salesStaff, staffMe, team as loadTeam, type CustomerFull, type DuplicateRow, type StaffMe, type Team } from '@/api/admin'
import { ApiError } from '@/api/client'
import { useRouter } from 'vue-router'
import { ORDER_STATUS } from '@/api/types'
import { dateTime, money } from '@/api/format'
import Icon from '@/components/Icon.vue'
import PointsManager from '@/components/PointsManager.vue'
import { callTo, telHref } from '@/composables/telegram'

const props = defineProps<{ id: string }>()
const router = useRouter()
const me = ref<StaffMe | null>(null)
staffMe().then((m) => (me.value = m)).catch(() => {})
const tm = ref<Team | null>(null)
loadTeam().then((t) => (tm.value = t)).catch(() => {})
// Закрепление за менеджером: старший — любого; менеджер может взять ничейного клиента себе
async function setManager(id: number | null) {
  busy.value = true; error.value = ''
  try {
    await adminApi(`/admin/customers/${props.id}/manager`, { method: 'PUT', body: { manager_id: id } })
    await load()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
/** Одобрить / отклонить регистрацию: одобренному открываются цены и заказ, клиенту уходит уведомление */
async function setAccess(status: 'approved' | 'pending' | 'rejected') {
  if (status === 'rejected' && !confirm('Отклонить регистрацию? Клиент не увидит цены и не сможет заказывать. Решение можно поменять позже.')) return
  busy.value = true; error.value = ''
  try { c.value = await adminApi<CustomerFull>(`/admin/customers/${props.id}/access`, { method: 'POST', body: { status } }) }
  catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function remove() {
  const x = c.value
  if (!x) return
  const n = x.stats.orders + x.stats.cancelled
  const msg = n
    ? `Удалить клиента «${x.name || 'Без имени'}» вместе с его заказами (${n})?\nЭто нельзя отменить.`
    : `Удалить клиента «${x.name || 'Без имени'}»?\nСпособы входа и заметки тоже удалятся. Это нельзя отменить.`
  if (!confirm(msg)) return
  busy.value = true; error.value = ''
  try {
    await adminApi(`/admin/customers/${props.id}?with_orders=${n ? 'true' : 'false'}`, { method: 'DELETE' })
    router.replace('/admin/customers')
  } catch (e) {
    error.value = e instanceof ApiError && e.status === 409 ? 'У клиента появились новые заказы — обновите страницу' : (e as Error).message
  } finally { busy.value = false }
}
const c = ref<CustomerFull | null>(null)
const orgPoint = (id: number) => { const p = c.value?.org?.points.find((x) => x.id === id); return p ? p.title || p.address : '' }
async function makeOrg() {
  if (!c.value) return
  const name = prompt('Название организации (ИП / ООО)', c.value.company || c.value.name || '')
  if (!name || name.trim().length < 2) return
  try {
    await adminApi(`/admin/customers/${c.value.id}/org`, { method: 'POST', body: { name: name.trim() } })
    c.value = await adminApi<CustomerFull>(`/admin/customers/${c.value.id}`)
  } catch (e) { alert((e as Error).message) }
}
/** Передать владение ИП другому участнику — в карточке любого человека этой ИП. */
async function makeOwner(m: { id: number; name: string }) {
  if (!c.value || !confirm(`Передать владение «${m.name}»?`)) return
  busy.value = true; error.value = ''
  try {
    await adminApi(`/admin/customers/${c.value.id}/org/transfer`, { method: 'POST', body: { member_id: m.id } })
    await load()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
/** Распустить ИП: участники становятся обычными клиентами, заказы и переписка остаются у них. */
async function dissolveOrg() {
  if (!c.value?.org) return
  const name = prompt('Введите название организации, чтобы распустить её:', '')
  if (!name) return
  if (name.trim() !== c.value.org.name) { alert('Название не совпадает'); return }
  busy.value = true; error.value = ''
  try {
    await adminApi(`/admin/customers/${c.value.id}/org`, { method: 'DELETE', body: { confirm_name: name.trim() } })
    await load()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const error = ref('')
const busy = ref(false)
const editing = ref(false)
const form = reactive({ name: '', phone: '', email: '', company: '', notes: '' })
const note = ref('')

async function load() {
  try { c.value = await adminApi<CustomerFull>(`/admin/customers/${props.id}`) } catch (e) { error.value = (e as Error).message }
  loadDups()
}
onMounted(load)

// ---------- похожие аккаунты и объединение
const dups = ref<DuplicateRow[]>([])
const mergeId = ref('')
async function loadDups() {
  try { dups.value = (await adminApi<{ items: DuplicateRow[] }>(`/admin/customers/${props.id}/duplicates`)).items } catch { dups.value = [] }
}
async function merge(otherId: number, label: string) {
  if (!confirm(`Объединить «${label}» с этим клиентом?\n\nЗаказы, способы входа, корзина и заметки перейдут сюда, второй аккаунт будет удалён. `
    + 'Почта и телефон этого клиента останутся основными, контакты второго — дополнительными. Отменить нельзя.')) return
  busy.value = true; error.value = ''
  try {
    c.value = await adminApi<CustomerFull>(`/admin/customers/${props.id}/merge`, { method: 'POST', body: { other_id: otherId } })
    mergeId.value = ''
    await loadDups()
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
watch(() => props.id, load)

function edit() {
  const x = c.value!
  Object.assign(form, { name: x.name ?? '', phone: x.phone ?? '', email: x.email ?? '', company: x.company ?? '', notes: x.notes ?? '' })
  editing.value = true
}
async function save() {
  busy.value = true; error.value = ''
  try { c.value = await adminApi(`/admin/customers/${props.id}`, { method: 'PATCH', body: { ...form } }); editing.value = false } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
// Персональная скидка: одно нажатие — сразу сохраняется; клиент видит её в корзине и заказах
const discBusy = ref(false)
const discSteps = computed(() => [0, 3, 5, 7, 10, 15].filter((x) => x <= (c.value?.max_discount ?? 15)))
async function setDiscount(pct: number) {
  if (!c.value || pct === c.value.discount_pct) return
  discBusy.value = true; error.value = ''
  try { c.value = await adminApi<CustomerFull>(`/admin/customers/${props.id}`, { method: 'PATCH', body: { discount_pct: pct } }) }
  catch (e) { error.value = (e as Error).message } finally { discBusy.value = false }
}
async function addNote() {
  if (!note.value.trim()) return
  busy.value = true
  try { c.value = await adminApi(`/admin/customers/${props.id}/notes`, { method: 'POST', body: { text: note.value } }); note.value = '' } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const tempPw = ref<{ email: string; password: string } | null>(null)
async function resetPassword() {
  if (!confirm('Выдать клиенту временный пароль для входа по email? Старый перестанет работать.')) return
  busy.value = true
  try { tempPw.value = await adminApi(`/admin/customers/${props.id}/password`, { method: 'POST' }) } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
// Доступ к управлению: сотрудник = этот же аккаунт сайта, без отдельной регистрации
const grantRole = ref<'manager' | 'admin' | 'owner' | 'purchasing' | 'storekeeper' | 'developer'>('manager')
const isDev = computed(() => me.value?.role === 'developer')
const canTouch = (role: string) => role === 'developer' ? isDev.value : role === 'owner' ? (isDev.value || me.value?.role === 'owner') : true
const grantNotify = ref(true)
const staffMsg = ref('')
async function grant(role = grantRole.value) {
  if (!c.value) return
  if (role === 'owner' && !confirm('Владелец получает полный доступ, включая сотрудников и настройки. Продолжить?')) return
  if (role === 'developer' && !confirm('Разработчик получает полный доступ, включая токены ботов и почту. Продолжить?')) return
  busy.value = true; error.value = ''; staffMsg.value = ''
  try {
    c.value = await adminApi<CustomerFull>(`/admin/customers/${props.id}/staff`, { method: 'POST', body: { role, notify: grantNotify.value } })
    staffMsg.value = 'Готово. Клиент откроет управление кнопкой «Управление» на сайте или в профиле — пароль не нужен.'
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function revoke() {
  if (!c.value || !confirm('Забрать доступ к управлению? Активные входы в админку завершатся.')) return
  busy.value = true; error.value = ''; staffMsg.value = ''
  try { c.value = await adminApi<CustomerFull>(`/admin/customers/${props.id}/staff`, { method: 'DELETE' }) }
  catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
const tgUrl = (x: CustomerFull) => x.identities.telegram?.username ? `https://t.me/${x.identities.telegram.username}` : x.identities.telegram ? `tg://user?id=${x.identities.telegram.id}` : null
const vkUrl = (x: CustomerFull) => x.identities.vk ? `https://vk.com/id${x.identities.vk.id}` : null
</script>

<template>
  <BackButton to="/admin/customers" label="Клиенты" />
  <p v-if="error" class="mt-3 rounded-2xl bg-wine-50 p-3 text-sm font-medium text-wine-800 dark:bg-night-line dark:text-wine-100">{{ error }}</p>

  <template v-if="c">
    <header class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1">
      <Avatar :name="c.name || c.company" :src="c.avatar" :id="c.id" :size="52" />
      <h1 class="h-serif text-3xl">{{ c.name || 'Без имени' }}</h1>
      <p v-if="c.company" class="pb-1 text-lg muted">{{ c.company }}</p>
    </header>
    <p class="mt-1 text-sm muted">Клиент с {{ dateTime(c.created_at) }}<template v-if="c.last_seen_at"> · был {{ dateTime(c.last_seen_at) }}</template></p>

    <!-- Проверка регистрации: пока не одобрен, клиент не видит цены и не может заказать -->
    <section v-if="c.access && c.access !== 'approved'" class="card mt-4 flex flex-wrap items-center gap-3 p-4"
      :class="c.access === 'pending' ? 'ring-2 ring-amber-300 dark:ring-amber-700' : 'ring-1 ring-red-200 dark:ring-red-900'">
      <Icon :name="c.access === 'pending' ? 'clock' : 'alert'" :size="22" :class="c.access === 'pending' ? 'text-amber-500' : 'text-red-500'" />
      <div class="min-w-0 flex-1">
        <p class="font-semibold">{{ c.access === 'pending' ? 'Регистрация ждёт одобрения' : 'Регистрация отклонена' }}</p>
        <p class="text-sm muted">
          <template v-if="c.access === 'pending'">Проверьте контакты. После одобрения клиенту откроются цены и заказ, он получит уведомление.</template>
          <template v-else>Клиент не видит цены и не может заказывать<template v-if="c.access_by"> · {{ c.access_by }}</template><template v-if="c.access_at">, {{ dateTime(c.access_at) }}</template></template>
        </p>
      </div>
      <div v-if="can(me, 'approve')" class="flex gap-2">
        <button v-if="c.access === 'pending'" class="btn-ghost h-10 px-4 text-sm" :disabled="busy" @click="setAccess('rejected')">Отклонить</button>
        <button class="btn-primary h-10 px-4 text-sm" :disabled="busy" @click="setAccess('approved')"><Icon name="check" :size="18" />Одобрить</button>
      </div>
    </section>
    <p v-else-if="c.access === 'approved' && c.access_by" class="mt-1 text-xs muted">Регистрацию одобрил(а) {{ c.access_by }}<template v-if="c.access_at">, {{ dateTime(c.access_at) }}</template>
      <button v-if="can(me, 'approve')" class="ml-2 underline" :disabled="busy" @click="setAccess('rejected')">отозвать доступ</button></p>

    <section class="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
      <div class="card p-4"><p class="text-xs muted">Заказов</p><p class="mt-1 text-2xl font-bold tabular-nums">{{ c.stats.orders }}</p><p v-if="c.stats.cancelled" class="text-[11px] muted">+{{ c.stats.cancelled }} отменено</p></div>
      <div class="card p-4"><p class="text-xs muted">Сумма заказов</p><p class="mt-1 text-2xl font-bold tabular-nums">{{ money(c.stats.spent) }}</p></div>
      <div class="card p-4"><p class="text-xs muted">Средний чек</p><p class="mt-1 text-2xl font-bold tabular-nums">{{ money(Math.round(c.stats.avg)) }}</p></div>
      <div class="card p-4"><p class="text-xs muted">Последний заказ</p><p class="mt-1 text-sm font-semibold">{{ c.stats.last_order_at ? dateTime(c.stats.last_order_at) : '—' }}</p></div>
    </section>

    <div class="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
      <div class="space-y-4">
        <section class="card p-5">
          <div class="flex items-center justify-between">
            <p class="text-sm font-semibold">История заказов</p>
            <RouterLink v-if="c.orders.length" :to="{ path: '/admin/orders', query: { customer_id: c.id } }" class="text-sm font-semibold text-wine-700 dark:text-wine-300">В списке заказов</RouterLink>
          </div>
          <p v-if="!c.orders.length" class="mt-3 text-sm muted">Заказов пока не было</p>
          <ul class="mt-2 divide-y divide-wine-50 dark:divide-night-line">
            <li v-for="o in c.orders" :key="o.id">
              <RouterLink :to="`/admin/orders/${o.id}`" class="flex items-center gap-3 py-2.5">
                <div class="min-w-0 flex-1">
                  <p class="text-sm font-semibold">№{{ o.number }} <span class="font-normal muted">· {{ dateTime(o.created_at) }}</span></p>
                  <p class="text-xs muted">{{ o.positions }} поз.<template v-if="o.comment"> · «{{ o.comment }}»</template></p>
                </div>
                <p class="text-sm font-semibold tabular-nums">{{ money(o.total) }}</p>
                <span class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold" :class="ORDER_STATUS[o.status].cls">{{ ORDER_STATUS[o.status].label }}</span>
              </RouterLink>
            </li>
          </ul>
        </section>

        <section v-if="c.favorites.length" class="card p-5">
          <p class="text-sm font-semibold">Чаще всего заказывает</p>
          <ul class="mt-2 space-y-1.5 text-sm">
            <li v-for="f in c.favorites" :key="f.title" class="flex justify-between gap-3"><span>{{ f.title }}</span><span class="shrink-0 tabular-nums muted">{{ f.orders }} заказ. · {{ f.qty }} уп.</span></li>
          </ul>
        </section>

        <section v-if="c.org" class="card p-5">
          <div class="flex items-center justify-between gap-2">
            <p class="text-sm font-semibold"><span class="mr-1 rounded bg-wine-100 px-1.5 text-[10px] font-bold text-wine-800 dark:bg-night-line dark:text-wine-100">ИП</span>{{ c.org.name }}</p>
            <RouterLink :to="`/admin/chats/${c.org.owner_id}`" class="text-sm font-semibold text-wine-700 hover:underline dark:text-wine-200">Чаты ИП</RouterLink>
          </div>
          <p class="mt-1 text-xs muted">{{ c.org.role === 'owner' ? 'Владелец организации' : c.org.all_points ? 'Отвечает за все адреса' : 'Отвечает за адреса: ' + (c.org.point_ids.map(orgPoint).join(', ') || 'не назначены') }}<template v-if="c.org.inn"> · ИНН {{ c.org.inn }}</template></p>
          <p class="mb-1 mt-3 text-xs font-semibold uppercase tracking-wide muted">Люди</p>
          <ul class="space-y-1 text-sm">
            <li v-for="m in c.org.members" :key="m.id" class="flex items-center justify-between gap-2">
              <span><RouterLink :to="`/admin/customers/${m.customer_id}`" class="font-semibold hover:underline">{{ m.name }}</RouterLink>
              <span class="text-xs muted"> · {{ m.role === 'owner' ? 'владелец' : m.all_points ? 'все адреса' : m.point_ids.map(orgPoint).join(', ') || 'без адресов' }}</span></span>
              <button v-if="m.role !== 'owner'" type="button" class="shrink-0 text-xs font-semibold text-wine-700 hover:underline dark:text-wine-200" :disabled="busy" @click="makeOwner(m)">Сделать владельцем</button>
            </li>
          </ul>
          <p class="mt-2 text-[11px] muted">Людей приглашает и раздаёт им адреса владелец ИП в своём профиле. Скидка ИП — скидка владельца.</p>
          <button type="button" class="btn-ghost mt-3 h-9 w-full text-sm text-wine-700 dark:text-wine-300" :disabled="busy" @click="dissolveOrg">Распустить ИП</button>
        </section>
        <section v-else class="card flex items-center gap-3 p-4">
          <p class="min-w-0 flex-1 text-xs muted">Несколько магазинов с разными людьми? Сделайте клиента владельцем ИП — он сам пригласит людей на адреса.</p>
          <button type="button" class="btn-ghost h-9 shrink-0 px-3 text-sm" :disabled="busy" @click="makeOrg">Сделать ИП</button>
        </section>

        <PointsManager :base="`/admin/customers/${c.id}/points`" staff :title="c.org ? 'Адреса ИП' : 'Точки и адреса'"
          hint="Магазины клиента: адрес и кто принимает. Выбираются при оформлении и в заказе." />

        <section class="card p-5">
          <p class="text-sm font-semibold">Заметки менеджера</p>
          <form class="mt-3 flex gap-2" @submit.prevent="addNote">
            <input v-model="note" class="input h-10 text-sm" maxlength="4000" placeholder="Например: предпочитает розы 60 см, звонить после 12" />
            <button class="btn-primary h-10 px-4 text-sm" :disabled="busy || !note.trim()">Добавить</button>
          </form>
          <ul class="mt-3 space-y-2">
            <li v-for="n in c.manager_notes" :key="n.id" class="rounded-2xl bg-amber-50 p-3 text-sm dark:bg-amber-900/20">
              <p class="whitespace-pre-line">{{ n.text }}</p>
              <p class="mt-1 text-xs muted">{{ n.by || (n.text.startsWith('💬 Клиент') ? 'Клиент' : 'Telegram') }} · {{ dateTime(n.at) }}</p>
            </li>
          </ul>
        </section>
      </div>

      <aside class="space-y-4">
        <section class="card p-5">
          <div class="flex items-baseline justify-between gap-2">
            <p class="text-sm font-semibold">Персональная скидка</p>
            <span v-if="c.discount_pct" class="text-sm font-bold text-emerald-700 dark:text-emerald-400">{{ c.discount_pct }}%</span>
          </div>
          <div class="mt-3 flex flex-wrap gap-1.5">
            <button v-for="x in discSteps" :key="x" class="chip h-9 px-3.5 tabular-nums" :class="{ 'chip-active': (c.discount_pct ?? 0) === x }" :disabled="discBusy"
              @click="setDiscount(x)">{{ x ? `${x}%` : 'Нет' }}</button>
          </div>
          <p class="mt-2 text-xs muted">Применяется к сумме новых заказов. Клиент видит скидку в корзине и в заказе.</p>
        </section>
        <section class="card p-5">
          <div class="flex items-center justify-between">
            <p class="text-sm font-semibold">Контакты</p>
            <button v-if="!editing" class="inline-flex items-center gap-1 text-sm font-semibold text-wine-700 dark:text-wine-300" @click="edit"><Icon name="edit" :size="16" />Изменить</button>
          </div>
          <form v-if="editing" class="mt-3 space-y-2" @submit.prevent="save">
            <input v-model="form.name" class="input h-10 text-sm" placeholder="Имя" maxlength="200" />
            <input v-model="form.phone" class="input h-10 text-sm" type="tel" placeholder="Телефон" maxlength="32" />
            <input v-model="form.email" class="input h-10 text-sm" type="email" placeholder="Email" maxlength="254" />
            <input v-model="form.company" class="input h-10 text-sm" placeholder="Компания" maxlength="200" />
            <textarea v-model="form.notes" class="input h-20 resize-none py-2 text-sm" placeholder="Постоянная пометка о клиенте" maxlength="4000" />
            <div class="flex gap-2"><button type="button" class="btn-ghost h-10 flex-1 text-sm" @click="editing = false">Отмена</button><button class="btn-primary h-10 flex-1 text-sm" :disabled="busy">Сохранить</button></div>
          </form>
          <template v-else>
            <dl class="mt-3 space-y-1.5 text-sm">
              <div class="flex gap-2"><dt class="w-20 muted">Телефон</dt><dd class="tabular-nums">{{ c.phone || '—' }}</dd></div>
              <div class="flex gap-2"><dt class="w-20 muted">Email</dt><dd class="break-all">{{ c.email || '—' }}</dd></div>
              <div class="flex gap-2"><dt class="w-20 muted">Компания</dt><dd>{{ c.company || '—' }}</dd></div>
            </dl>
            <p v-if="c.notes" class="mt-3 rounded-2xl bg-amber-50 p-3 text-sm dark:bg-amber-900/20">{{ c.notes }}</p>
            <div class="mt-4 grid grid-cols-2 gap-2">
              <a v-if="c.phone" :href="telHref(c.phone)" @click="callTo($event, c.phone)" class="btn-primary h-10 text-sm"><Icon name="phone" :size="16" />Позвонить</a>
              <a v-if="tgUrl(c)" :href="tgUrl(c)!" target="_blank" rel="noopener" class="btn-ghost h-10 text-sm"><Icon name="send" :size="16" />Telegram</a>
              <a v-if="vkUrl(c)" :href="vkUrl(c)!" target="_blank" rel="noopener" class="btn-ghost h-10 text-sm">VK</a>
              <a v-if="c.identities?.max?.username" :href="`https://max.ru/${c.identities.max.username}`" target="_blank" rel="noopener" class="btn-ghost h-10 text-sm">MAX</a>
              <a v-if="c.email" :href="`mailto:${c.email}`" class="btn-ghost h-10 text-sm"><Icon name="mail" :size="16" />Письмо</a>
            </div>
          </template>
        </section>

        <section class="card p-5">
          <p class="flex items-center gap-2 text-sm font-semibold"><Icon name="user" :size="16" />Менеджер клиента</p>
          <p class="mt-1 text-xs muted">Заказы клиента уходят только закреплённому менеджеру. Без менеджера — старшим менеджерам.</p>
          <select v-if="tm?.me.senior" :value="c.manager_id ?? ''" class="input mt-3 h-10 py-0 text-sm" :disabled="busy"
            @change="setManager(($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null)">
            <option value="">— не закреплён —</option>
            <option v-for="m in salesStaff(tm)" :key="m.id" :value="m.id">{{ m.name }} · {{ m.role_label }}</option>
          </select>
          <template v-else>
            <p class="mt-2 text-sm font-semibold">{{ c.manager || 'Не закреплён' }}</p>
            <button v-if="!c.manager_id && tm" class="btn-primary mt-3 h-10 w-full text-sm" :disabled="busy" @click="setManager(tm.me.id)">Взять клиента себе</button>
          </template>
        </section>

        <section v-if="canManage(me) || c.staff" class="card p-5" :class="c.staff ? 'ring-1 ring-wine-200 dark:ring-wine-900' : ''">
          <p class="flex items-center gap-2 text-sm font-semibold"><Icon name="settings" :size="16" />Доступ к управлению</p>
          <template v-if="c.staff">
            <p class="mt-2 text-sm">Сотрудник · <b>{{ c.staff.role_label }}</b><template v-if="c.staff.id === me?.id"> (это вы)</template></p>
            <p class="mt-1 text-xs muted">Входит в управление этим же аккаунтом сайта.<template v-if="c.staff.notify"> Получает заказы в Telegram.</template></p>
            <div v-if="canManage(me) && c.staff.id !== me?.id" class="mt-3 flex flex-wrap gap-2">
              <select :value="c.staff.role" class="input h-9 w-auto flex-1 py-0 text-sm" :disabled="busy || !canTouch(c.staff.role)"
                @change="grant(($event.target as HTMLSelectElement).value as any)">
                <option value="manager">Менеджер</option><option value="admin">Старший менеджер</option><option value="purchasing">Закупка</option><option value="storekeeper">Кладовщик</option>
                <option v-if="canTouch('owner') || c.staff.role === 'owner'" value="owner">Владелец</option>
                <option v-if="isDev || c.staff.role === 'developer'" value="developer">Разработчик</option>
              </select>
              <button class="btn h-9 px-3 text-sm text-wine-700 hover:bg-wine-50 dark:text-wine-300 dark:hover:bg-night-line" :disabled="busy || !canTouch(c.staff.role)" @click="revoke">Забрать доступ</button>
            </div>
          </template>
          <template v-else>
            <p class="mt-1 text-xs muted">Будет входить в управление своим аккаунтом.</p>
            <select v-model="grantRole" class="input mt-3 h-10 py-0 text-sm">
              <option value="manager">Менеджер — свои клиенты и их заказы</option>
              <option value="admin">Старший менеджер — все клиенты, назначение менеджеров</option>
              <option value="purchasing">Закупка — прайс, каталог, наличие</option>
              <option value="storekeeper">Кладовщик — сборка заказов, без цен и контактов</option>
              <option v-if="canTouch('owner')" value="owner">Владелец — всё, включая сотрудников</option>
              <option v-if="isDev" value="developer">Разработчик — полный доступ и подключения</option>
            </select>
            <label v-if="c.identities.telegram" class="mt-2 flex items-center gap-2 text-sm"><input v-model="grantNotify" type="checkbox" class="accent-wine-700" />Присылать новые заказы в Telegram</label>
            <button class="btn-primary mt-3 h-10 w-full text-sm" :disabled="busy" @click="grant()">Сделать сотрудником</button>
          </template>
          <p v-if="staffMsg" class="mt-2 text-xs font-medium text-emerald-700 dark:text-emerald-400">{{ staffMsg }}</p>
        </section>

        <section class="card p-5">
          <p class="text-sm font-semibold">Способы входа</p>
          <p v-if="!Object.keys(c.identities).length" class="mt-2 text-sm muted">Нет подтверждённых</p>
          <button v-if="c.identities.email" class="btn-ghost mt-3 h-9 w-full text-xs" :disabled="busy" @click="resetPassword">Выдать временный пароль</button>
          <p v-if="tempPw" class="mt-2 rounded-xl bg-amber-50 p-3 text-sm dark:bg-amber-900/20">Передайте клиенту: email <b>{{ tempPw.email }}</b>, пароль <b class="font-mono">{{ tempPw.password }}</b></p>
          <ul class="mt-2 space-y-2 text-sm">
            <li v-for="(i, p) in c.identities" :key="p" class="flex items-start justify-between gap-3">
              <span class="font-medium">{{ PROVIDER_LABEL[p] ?? p }}</span>
              <span class="text-right text-xs muted">
                <span class="block break-all font-mono">{{ p === 'email' ? i.id : `ID ${i.id}` }}</span>
                <span v-if="i.username" class="block">@{{ i.username }}</span>
                <span class="block">с {{ dateTime(i.since) }}</span>
              </span>
            </li>
          </ul>
        </section>

        <section v-if="c.contacts?.length" class="card p-5">
          <p class="text-sm font-semibold">Дополнительные контакты</p>
          <p class="mt-0.5 text-xs muted">Из привязанных VK, Telegram, MAX или объединённых аккаунтов. Основные — в карточке выше.</p>
          <ul class="mt-2 space-y-1.5 text-sm">
            <li v-for="x in c.contacts" :key="x.kind + x.value" class="flex items-center gap-2">
              <Icon :name="x.kind === 'email' ? 'mail' : 'phone'" :size="15" class="muted" />
              <span class="min-w-0 flex-1 truncate">{{ x.value }}</span>
              <span class="text-xs muted">{{ ({ vk: 'VK', telegram: 'Telegram', max: 'MAX', merge: 'объединение' } as Record<string, string>)[x.source] ?? x.source }}</span>
            </li>
          </ul>
        </section>

        <section v-if="dups.length || can(me, 'delete')" class="card p-5" :class="dups.length ? 'ring-1 ring-amber-300 dark:ring-amber-800' : ''">
          <p class="text-sm font-semibold">{{ dups.length ? 'Возможные дубли' : 'Объединить аккаунты' }}</p>
          <p class="mt-0.5 text-xs muted">Один человек зарегистрировался дважды (например, по почте и через Telegram)? Объедините — заказы сохранятся.</p>
          <ul v-if="dups.length" class="mt-3 space-y-2">
            <li v-for="d in dups" :key="d.id" class="rounded-xl border border-wine-100 p-3 text-sm dark:border-night-line">
              <div class="flex items-start justify-between gap-2">
                <RouterLink :to="`/admin/customers/${d.id}`" class="min-w-0 font-semibold hover:underline">{{ d.name || d.email || d.phone || `#${d.id}` }}</RouterLink>
                <span class="shrink-0 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-900/30 dark:text-amber-200">{{ d.reason }}</span>
              </div>
              <p class="mt-0.5 text-xs muted">{{ [d.email, d.phone].filter(Boolean).join(' · ') || 'без контактов' }} · заказов: {{ d.orders }}
                <template v-if="Object.keys(d.identities).length"> · {{ Object.keys(d.identities).map((p) => PROVIDER_LABEL[p] ?? p).join(', ') }}</template></p>
              <button v-if="can(me, 'delete')" class="btn-ghost mt-2 h-8 w-full text-xs" :disabled="busy" @click="merge(d.id, d.name || d.email || `#${d.id}`)">Объединить с этим клиентом</button>
            </li>
          </ul>
          <form v-if="can(me, 'delete')" class="mt-3 flex gap-2" @submit.prevent="merge(Number(mergeId), `клиента #${mergeId}`)">
            <input v-model="mergeId" class="input h-9 flex-1 text-sm" inputmode="numeric" pattern="\d+" placeholder="ID другого клиента" required />
            <button class="btn-ghost h-9 px-3 text-xs" :disabled="busy || !mergeId">Объединить</button>
          </form>
        </section>

        <section class="card p-5">
          <p class="text-sm font-semibold">Активность</p>
          <ol class="mt-3 space-y-2.5 border-l-2 border-wine-100 pl-4 text-sm dark:border-night-line">
            <li v-for="(a, i) in c.activity" :key="i" class="relative">
              <span class="absolute -left-[1.4rem] top-1.5 h-2.5 w-2.5 rounded-full" :class="a.kind === 'order' ? 'bg-wine-600' : 'bg-wine-200 dark:bg-night-line'" />
              <RouterLink v-if="a.order_id" :to="`/admin/orders/${a.order_id}`" class="font-medium hover:underline">{{ a.text }}</RouterLink>
              <p v-else class="font-medium">{{ a.text }}</p>
              <p class="text-xs muted">{{ dateTime(a.at) }}</p>
            </li>
          </ol>
        </section>
      </aside>
    </div>
    <!-- удаление — в самом конце страницы, чтобы не нажать случайно -->
    <div v-if="can(me, 'delete')" class="mt-8 flex justify-center border-t border-wine-100 pt-5 dark:border-night-line lg:justify-end">
      <button class="btn h-10 gap-1.5 px-4 text-sm text-red-600 hover:bg-red-50 dark:text-red-300 dark:hover:bg-red-900/20" :disabled="busy" @click="remove"><Icon name="trash" :size="16" />Удалить клиента</button>
    </div>
  </template>
</template>
