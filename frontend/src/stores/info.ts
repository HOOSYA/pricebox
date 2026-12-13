import { defineStore } from 'pinia'
import { api } from '@/api/client'
import type { Category, PublicInfo } from '@/api/types'
import { applyBrand } from '@/composables/brand'
import { vocab } from '@/api/format'

export const useInfo = defineStore('info', {
  state: () => ({ info: null as PublicInfo | null, categories: [] as Category[], loaded: false }),
  getters: {
    has: (s) => (m: string) => !!s.info?.modules?.includes(m),
    rootCategories: (s) => s.categories.filter((c) => !c.parent_id && c.count > 0),
  },
  actions: {
    async load(force = false) {
      if (this.loaded && !force) return
      const [info, categories] = await Promise.all([
        api<PublicInfo>('/public/info'),
        api<Category[]>('/catalog/categories'),
      ])
      this.info = info
      if (info.brand) applyBrand(info.brand)
      if (info.vocab) vocab.value = info.vocab
      this.categories = categories
      this.loaded = true
    },
  },
})
