<script setup lang="ts">
// Права ролей (только разработчик): матрица «роль × право». Разработчику доступно всё всегда.
import { computed, onMounted, ref } from 'vue'
import { adminApi } from '@/api/admin'
import Icon from '@/components/Icon.vue'

interface Perm { key: string; label: string; hint: string }
interface Role { role: string; label: string; perms: string[]; defaults: string[]; custom: boolean }
interface Data { perms: Perm[]; roles: Role[] }
const data = ref<Data | null>(null)
const draft = ref<Record<string, Set<string>>>({})
const busy = ref(false)
const mrole = ref("")
const ok = ref('')
const err = ref('')

function fill(d: Data) {
  data.value = d
  draft.value = Object.fromEntries(d.roles.map((r) => [r.role, new Set(r.perms)]))
}
onMounted(async () => { try { fill(await adminApi<Data>('/admin/dev/permissions')) } catch (e) { err.value = (e as Error).message } })
function toggle(role: string, perm: string) {
  const s = new Set(draft.value[role]); s.has(perm) ? s.delete(perm) : s.add(perm)
  draft.value = { ...draft.value, [role]: s }
}
const changed = computed(() => (data.value?.roles ?? []).filter((r) => {
  const d = draft.value[r.role]
  return !!d && (d.size !== r.perms.length || r.perms.some((p) => !d.has(p)))
}))
const isDefault = (r: Role, p: string) => r.defaults.includes(p) === !!draft.value[r.role]?.has(p)
async function act(fn: () => Promise<Data>, msg: string) {
  busy.value = true; ok.value = ''; err.value = ''
  try { fill(await fn()); ok.value = msg } catch (e) { err.value = (e as Error).message } finally { busy.value = false }
}
const save = () => act(() => adminApi<Data>('/admin/dev/permissions', { method: 'PUT', body: { roles: Object.fromEntries(changed.value.map((r) => [r.role, [...draft.value[r.role]]])) } }),
  'Права сохранены — действуют сразу, сотрудникам достаточно обновить страницу')
const reset = () => { if (confirm('Вернуть права всех ролей по умолчанию?')) act(() => adminApi<Data>('/admin/dev/permissions', { method: 'DELETE' }), 'Права по умолчанию восстановлены') }
</script>

<template>
  <section class="card p-5">
    <!-- телефон: выбираем роль, ниже — её права переключателями (таблица на всю ширину не помещается) -->
    <div v-if="data" class="lg:hidden">
      <div class="no-scrollbar -mx-5 flex gap-2 overflow-x-auto px-5">
        <button v-for="r in data.roles" :key="r.role" type="button" class="chip h-9 shrink-0 text-sm" :class="(mrole || data.roles[0]?.role) === r.role ? 'chip-active' : ''"
          @click="mrole = r.role">{{ r.label }}<span v-if="r.custom" class="text-[10px] opacity-75">●</span></button>
      </div>
      <ul class="mt-3 divide-y divide-wine-50 dark:divide-night-line">
        <li v-for="p in data.perms" :key="p.key">
          <label class="flex cursor-pointer items-start gap-3 py-3">
            <span class="min-w-0 flex-1"><span class="block text-sm font-medium">{{ p.label }}<span v-if="!isDefault(data.roles.find((x) => x.role === (mrole || data!.roles[0]?.role))!, p.key)" class="ml-1 text-[10px] text-wine-600 dark:text-wine-300">●</span></span>
              <span class="block text-xs muted">{{ p.hint }}</span></span>
            <input type="checkbox" class="toggle mt-0.5 shrink-0" :disabled="busy" :checked="draft[mrole || data.roles[0]?.role]?.has(p.key)"
              @change="toggle(mrole || data.roles[0]?.role, p.key)" />
          </label>
        </li>
      </ul>
    </div>
    <div v-if="data" class="-mx-6 overflow-x-auto px-6 max-lg:hidden">
      <table class="w-full min-w-[640px] text-sm">
        <thead>
          <tr class="text-left">
            <th class="py-2 pr-3 font-medium muted">Право</th>
            <th v-for="r in data.roles" :key="r.role" class="w-28 px-2 py-2 text-center text-xs font-semibold">{{ r.label }}<span v-if="r.custom" class="block text-[10px] font-normal text-wine-600 dark:text-wine-300">изменено</span></th>
          </tr>
        </thead>
        <tbody class="divide-y divide-wine-50 dark:divide-night-line">
          <tr v-for="p in data.perms" :key="p.key">
            <td class="py-2.5 pr-3"><p class="font-medium">{{ p.label }}</p><p class="text-xs muted">{{ p.hint }}</p></td>
            <td v-for="r in data.roles" :key="r.role" class="px-2 text-center">
              <button type="button" class="mx-auto grid h-8 w-8 place-items-center rounded-xl border-2 transition" :disabled="busy"
                :class="draft[r.role]?.has(p.key) ? 'border-wine-700 bg-wine-700 text-white' : 'border-wine-100 dark:border-night-line'"
                :title="isDefault(r, p.key) ? 'как по умолчанию' : 'отличается от умолчания'" :aria-pressed="draft[r.role]?.has(p.key)" :aria-label="`${r.label}: ${p.label}`"
                @click="toggle(r.role, p.key)">
                <Icon v-if="draft[r.role]?.has(p.key)" name="check" :size="16" />
              </button>
              <span v-if="!isDefault(r, p.key)" class="mt-0.5 block text-[10px] text-wine-600 dark:text-wine-300">●</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="mt-4 flex flex-wrap gap-2">
      <button class="btn-primary h-10 text-sm" :disabled="busy || !changed.length" @click="save"><Icon name="check" :size="16" />Сохранить<template v-if="changed.length"> ({{ changed.length }})</template></button>
      <button class="btn-ghost h-10 text-sm" :disabled="busy || !data?.roles.some((r) => r.custom)" @click="reset"><Icon name="refresh" :size="16" />По умолчанию</button>
    </div>
    <p class="mt-3 text-xs muted">● — изменено. «Заказы всех менеджеров» + «Заказы и клиенты» — старший менеджер: ему приходят заказы клиентов без менеджера.</p>
    <p v-if="err" class="mt-3 text-sm font-medium text-red-700 dark:text-red-300">{{ err }}</p>
    <p v-if="ok" class="mt-3 text-sm font-medium text-emerald-700 dark:text-emerald-400">{{ ok }}</p>
  </section>
</template>
