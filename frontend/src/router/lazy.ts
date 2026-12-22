// Ленивые страницы на плохой связи и после выкладки новой версии.
// Обрыв при загрузке файла страницы — повторяем; файла уже нет (вышла новая версия) — перезагрузка один раз.

const CHUNK_RE = /dynamically imported module|Importing a module script failed|error loading dynamically imported|Failed to fetch|Unable to preload|Load failed|ChunkLoadError/i

export const isChunkError = (e: unknown) => CHUNK_RE.test(String((e as Error)?.message ?? e))

const KEY = 'chunk_reload'
/** Перезагрузка страницы, но не чаще раза в 30 с (иначе при сломанном файле — вечный цикл). false — не перезагружаемся. */
export function reloadOnce(): boolean {
  if (navigator.onLine === false) return false  // без сети перезагрузка даст пустую страницу браузера
  const last = Number(sessionStorage.getItem(KEY)) || 0
  if (Date.now() - last < 30_000) return false
  sessionStorage.setItem(KEY, String(Date.now()))
  location.reload()
  return true
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** Обёртка для () => import(...): при сбое сети ещё две попытки. Браузер может запомнить неудачный импорт,
 *  поэтому последняя попытка — тот же файл с меткой в адресе. */
export function lazy<T>(load: () => Promise<T>): () => Promise<T> {
  return async () => {
    try { return await load() } catch (e) {
      if (!isChunkError(e)) throw e
      await sleep(1200)
      try { return await load() } catch (e2) {
        const url = String((e2 as Error)?.message).match(/https?:\/\/\S+?\.js/)?.[0]
        if (!url) throw e2
        await sleep(1500)
        return import(/* @vite-ignore */ `${url}?r=${Date.now()}`) as Promise<T>
      }
    }
  }
}
