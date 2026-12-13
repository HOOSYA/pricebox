<script setup lang="ts">
// Отписка из письма: сразу отписываем (так требуют почтовики), даём вернуть одним нажатием.
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '@/api/client'
import Icon from '@/components/Icon.vue'

const route = useRoute()
const t = String(route.query.t ?? '')
const state = ref<{ email: string; unsubscribed: boolean } | null>(null)
const error = ref('')
const busy = ref(false)
async function set(back: boolean) {
  busy.value = true; error.value = ''
  try { state.value = await api('/mail/unsubscribe', { method: 'POST', body: { t, back } }) }
  catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
onMounted(() => set(false))
</script>

<template>
  <main class="pt-safe pb-nav grid min-h-[80dvh] place-items-center px-4">
    <div class="card w-full max-w-sm p-7 text-center">
      <span class="mx-auto grid h-12 w-12 place-items-center rounded-2xl" :class="state?.unsubscribed === false ? 'bg-emerald-600 text-white' : 'bg-wine-700 text-white'">
        <Icon :name="state?.unsubscribed === false ? 'check' : 'mail'" />
      </span>
      <template v-if="state">
        <h1 class="h-serif mt-4 text-2xl">{{ state.unsubscribed ? 'Вы отписались' : 'Вы снова подписаны' }}</h1>
        <p class="mt-2 text-sm muted">
          <template v-if="state.unsubscribed">Прайс больше не будет приходить на <b>{{ state.email }}</b>.</template>
          <template v-else>Актуальный прайс снова будет приходить на <b>{{ state.email }}</b>.</template>
        </p>
        <button v-if="state.unsubscribed" class="btn-ghost mt-5 w-full" :disabled="busy" @click="set(true)">Подписаться обратно</button>
        <RouterLink to="/catalog" class="btn-primary mt-2 w-full">Открыть прайс</RouterLink>
      </template>
      <p v-else-if="error" class="mt-4 text-sm">{{ error }}</p>
      <p v-else class="mt-4 text-sm muted">Минутку…</p>
    </div>
  </main>
</template>
