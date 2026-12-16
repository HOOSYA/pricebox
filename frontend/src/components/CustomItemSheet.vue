<script setup lang="ts">
// «Своя позиция» в предзаказе: клиент описывает словами то, чего нет в каталоге, — менеджер найдёт и назовёт цену.
import { nextTick, ref, watch } from 'vue'
import BottomSheet from './BottomSheet.vue'
import QtyStepper from './QtyStepper.vue'
import Icon from './Icon.vue'
import { usePreCart } from '@/stores/cart'

const props = defineProps<{ open: boolean; initial?: string }>()
const emit = defineEmits<{ close: [] }>()
const cart = usePreCart()
const title = ref('')
const qty = ref(1)
const unit = ref<'pack' | 'piece'>('pack')
const input = ref<HTMLTextAreaElement | null>(null)

watch(() => props.open, async (o) => {
  if (!o) return
  title.value = props.initial?.trim() || ''
  qty.value = 1
  await nextTick()
  if (!matchMedia('(pointer: coarse)').matches) input.value?.focus()
})

function add(more = false) {
  if (title.value.trim().length < 2) { input.value?.focus(); return }
  cart.addCustom(title.value, qty.value, unit.value)
  if (more) { title.value = ''; qty.value = 1; input.value?.focus() } else emit('close')
}
</script>

<template>
  <BottomSheet :open="open" title="Своя позиция" @close="emit('close')">
    <form class="space-y-4 pb-2" @submit.prevent="add()">
      <p class="text-sm leading-relaxed muted">Нет в каталоге — закажем. Опишите, что нужно: менеджер найдёт и назовёт цену.</p>
      <label class="block">
        <span class="mb-1.5 block text-sm font-medium">Что нужно</span>
        <textarea ref="input" v-model="title" class="input h-24 resize-none py-3" maxlength="200" enterkeyhint="done"
          placeholder="Например: роза Эксплорер, 60 см, красная" @keydown.enter.exact.prevent="add()" />
      </label>
      <div class="flex flex-wrap items-center gap-3">
        <QtyStepper v-model="qty" :min="1" class="w-36" />
        <div class="seg flex-1" role="radiogroup" aria-label="Единица">
          <button type="button" class="seg-item" :class="{ 'seg-on': unit === 'pack' }" @click="unit = 'pack'">упак.</button>
          <button type="button" class="seg-item" :class="{ 'seg-on': unit === 'piece' }" @click="unit = 'piece'">шт.</button>
        </div>
      </div>
      <div class="flex gap-2 pt-1">
        <button type="button" class="btn-ghost h-12 px-4" :disabled="title.trim().length < 2" @click="add(true)">Ещё одну</button>
        <button class="btn-primary h-12 flex-1" :disabled="title.trim().length < 2"><Icon name="plus" :size="18" />В предзаказ</button>
      </div>
    </form>
  </BottomSheet>
</template>
