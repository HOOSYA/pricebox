// Очередь загрузки фото карточек. В холодильнике связь «одна палка»: раньше при обрыве фото просто пропадало
// и его приходилось снимать заново. Теперь каждое фото сначала кладём в память телефона (IndexedDB), отправляем
// по очереди (по 2 сразу), при обрыве сети сами повторяем, когда связь вернётся, а при ошибке сервера —
// показываем кнопку «Повторить». Фото хранится, пока сервер его не принял: даже если закрыть приложение.
import { reactive, watch } from 'vue'
import { ApiError, upload } from '@/api/client'
import { netDown } from './network'

export interface PhotoJob {
  key: string
  /** Карточки: одна — обычная загрузка, несколько — одно фото на все выбранные */
  ids: number[]
  title: string
  fx: number
  fy: number
  /** Из списка каталога: новое фото главное + тем же сортам без фото (как раньше) */
  fromList: boolean
  /** Из карточки: id родственных карточек, которым то же фото */
  also: number[]
  files: { name: string; type: string; blob: Blob }[]
  pct: number
  state: 'wait' | 'send' | 'proc' | 'retry' | 'fail'
  error: string
  tries: number
}

type Done = (job: PhotoJob, res: any) => void

export const photoJobs = reactive<PhotoJob[]>([])
const listeners = new Set<Done>()
export function onPhotoDone(fn: Done) { listeners.add(fn); return () => listeners.delete(fn) }

// ---------- IndexedDB (без библиотек)
const DB = 'flowerdash-photos', STORE = 'jobs'
function idb(): Promise<IDBDatabase | null> {
  return new Promise((res) => {
    try {
      const r = indexedDB.open(DB, 1)
      r.onupgradeneeded = () => r.result.createObjectStore(STORE, { keyPath: 'key' })
      r.onsuccess = () => res(r.result)
      r.onerror = () => res(null)
    } catch { res(null) }
  })
}
async function tx(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest | void): Promise<any> {
  const db = await idb()
  if (!db) return null
  return new Promise((res) => {
    const t = db.transaction(STORE, mode)
    const req = fn(t.objectStore(STORE))
    t.oncomplete = () => { res(req ? (req as IDBRequest).result : null); db.close() }
    t.onerror = t.onabort = () => { res(null); db.close() }
  })
}
const plain = (j: PhotoJob) => ({ key: j.key, ids: [...j.ids], title: j.title, fx: j.fx, fy: j.fy, fromList: j.fromList,
  also: [...j.also], files: j.files.map((f) => ({ ...f })), tries: j.tries })
const save = (j: PhotoJob) => tx('readwrite', (s) => { s.put(plain(j)) })
const drop = (key: string) => tx('readwrite', (s) => { s.delete(key) })

let restored = false
/** Вернуть в очередь фото, которые не успели уйти (после закрытия приложения/обрыва) */
export async function restorePhotoJobs() {
  if (restored) return
  restored = true
  const rows: any[] = (await tx('readonly', (s) => s.getAll())) ?? []
  for (const r of rows) {
    if (photoJobs.some((j) => j.key === r.key)) continue
    photoJobs.push({ ...r, pct: 0, state: 'wait', error: '' })
  }
  pump()
}

export function addPhotoJob(o: { ids: number[]; title: string; files: File[]; fx: number; fy: number; fromList?: boolean; also?: number[] }) {
  const job: PhotoJob = {
    key: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, ids: [...o.ids], title: o.title, fx: o.fx, fy: o.fy,
    fromList: !!o.fromList, also: o.also ?? [], files: o.files.map((f) => ({ name: f.name, type: f.type, blob: f })),
    pct: 0, state: 'wait', error: '', tries: 0,
  }
  photoJobs.push(job)
  save(job)
  pump()
  return job
}

export function jobFor(id: number) { return photoJobs.find((j) => j.ids.includes(id)) }

export function retryPhotoJob(j: PhotoJob) { j.state = 'wait'; j.error = ''; j.pct = 0; pump() }
export function dropPhotoJob(j: PhotoJob) {
  const i = photoJobs.indexOf(j)
  if (i >= 0) photoJobs.splice(i, 1)
  drop(j.key)
}

let running = 0
const PARALLEL = 2
let timer: number | undefined
function pump() {
  while (running < PARALLEL) {
    const job = photoJobs.find((j) => j.state === 'wait')
    if (!job) return
    running++
    send(job).finally(() => { running--; pump() })
  }
}

async function send(job: PhotoJob) {
  job.state = 'send'; job.pct = 0; job.tries++
  const fd = new FormData()
  for (const f of job.files) fd.append('files', new File([f.blob], f.name, { type: f.type || 'image/jpeg' }))
  fd.append('focus_x', String(job.fx)); fd.append('focus_y', String(job.fy))
  let path = `/admin/catalog/products/${job.ids[0]}/images`
  if (job.ids.length > 1) { path = '/admin/catalog/images/bulk'; fd.append('product_ids', job.ids.join(',')) }
  else if (job.fromList) { fd.append('main', 'true'); fd.append('family', 'true') }
  else if (job.also.length) fd.append('also', job.also.join(','))
  try {
    const res = await upload<any>(path, fd, { staff: true, onProgress: (p) => { job.pct = p; if (p >= 100) job.state = 'proc' } })
    const i = photoJobs.indexOf(job)
    if (i >= 0) photoJobs.splice(i, 1)
    drop(job.key)
    listeners.forEach((fn) => { try { fn(job, res) } catch { /* ignore */ } })
  } catch (e) {
    const err = e as ApiError
    if (err?.status === 0 || err?.status === 502 || err?.status === 503 || err?.status === 504) {
      // Нет связи — фото лежит в памяти телефона; повторим сами, когда связь появится (или через паузу)
      job.state = 'retry'; job.error = ''
      clearTimeout(timer)
      timer = window.setTimeout(kick, Math.min(30_000, 3000 * job.tries))
    } else {
      job.state = 'fail'; job.error = err?.message || 'Не удалось загрузить'
    }
  }
}

function kick() { for (const j of photoJobs) if (j.state === 'retry') j.state = 'wait'; pump() }
watch(netDown, (d) => { if (!d) kick() })
if (typeof window !== 'undefined') {
  window.addEventListener('online', kick)
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') kick() })
}
