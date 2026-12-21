// Фото перед отправкой: уменьшаем прямо на телефоне. С камеры приходит 5–10 МБ, а сервер всё равно хранит
// не больше 1280×1600 — при слабом сигнале (холодильник) крупный файл не успевает уйти до обрыва.
// 1800 px по длинной стороне и JPEG 0,85 ≈ 300–500 КБ: в 10–20 раз легче, качество на экране то же.
import { ApiError, api } from '@/api/client'

export async function shrinkImage(file: File, max = 1800, quality = 0.85): Promise<File> {
  if (!/^image\//.test(file.type) || /gif|svg/.test(file.type)) return file
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' } as ImageBitmapOptions)
    const k = Math.min(1, max / Math.max(bmp.width, bmp.height))
    if (k === 1 && file.size < 700_000 && /jpe?g|webp/.test(file.type)) { bmp.close(); return file }
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    bmp.close()
    const blob = await new Promise<Blob | null>((res) => c.toBlob(res, 'image/jpeg', quality))
    if (!blob || blob.size >= file.size) return file
    return new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' })
  } catch { return file }
}

/** Отправка фото с повтором при обрыве связи (до 4 попыток, паузы растут). Ошибки сервера не повторяем. */
export async function uploadWithRetry<T>(path: string, makeForm: () => FormData, staff?: boolean): Promise<T> {
  for (let i = 0; ; i++) {
    try {
      return await api<T>(path, { method: 'POST', body: makeForm(), staff, timeout: 90_000 })
    } catch (e) {
      const net = e instanceof ApiError && [0, 408, 502, 503, 504].includes(e.status)
      if (!net || i >= 3) throw e
      await new Promise((r) => setTimeout(r, 2000 * (i + 1)))
    }
  }
}
