// Дерево категорий (до трёх уровней): плоский список в порядке обхода и вспомогательные функции.
export const MAX_DEPTH = 3
interface Node { id: number; parent_id: number | null; name: string }

/** Обход в глубину: категория, её уровень (0 — верхний) и путь названий. */
export function flatten<T extends Node>(cats: T[]): { c: T; depth: number; path: string[] }[] {
  const out: { c: T; depth: number; path: string[] }[] = []
  const walk = (pid: number | null, depth: number, path: string[]) => {
    for (const c of cats) if ((c.parent_id ?? null) === pid) { out.push({ c, depth, path: [...path, c.name] }); walk(c.id, depth + 1, [...path, c.name]) }
  }
  walk(null, 0, [])
  return out
}

/** Цепочка от верхнего уровня до категории: [корень, …, сама категория]. */
export function chain<T extends Node>(cats: T[], id: number | null | undefined): T[] {
  const out: T[] = []
  let c = cats.find((x) => x.id === id)
  while (c && !out.includes(c)) { out.unshift(c); c = cats.find((x) => x.id === c!.parent_id) }
  return out
}

/** id категории и всех потомков. */
export function subtreeIds<T extends Node>(cats: T[], id: number): number[] {
  const ids = [id]
  for (let i = 0; i < ids.length; i++) for (const c of cats) if (c.parent_id === ids[i]) ids.push(c.id)
  return ids
}

/** Сколько уровней занимает ветка (лист — 1). */
export function height<T extends Node>(cats: T[], id: number): number {
  return 1 + Math.max(0, ...cats.filter((c) => c.parent_id === id).map((c) => height(cats, c.id)))
}
