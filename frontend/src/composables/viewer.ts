// Один просмотрщик фото на всё приложение (App.vue); карточки каталога открывают его по нажатию на фото.
import { ref } from 'vue'

export const viewer = ref<{ id: number; title: string; first?: string } | null>(null)
export function openPhotos(id: number, title: string, first?: string) { viewer.value = { id, title, first } }
