"""Дерево категорий: до трёх уровней («Розы → Роза кустовая → Экуанрос»)."""
from sqlalchemy import or_, select

from app.models import Category

MAX_DEPTH = 3


def subtree(category_id: int):
    """id категории и всех её потомков (для фильтра «группа со всеми подгруппами»)."""
    kids = select(Category.id).where(Category.parent_id == category_id)
    return select(Category.id).where(or_(Category.id == category_id, Category.parent_id == category_id,
                                         Category.parent_id.in_(kids)))


def ancestors(c, by_id: dict) -> list:
    out, seen = [], {c.id}
    p = by_id.get(c.parent_id)
    while p and p.id not in seen:
        out.append(p)
        seen.add(p.id)
        p = by_id.get(p.parent_id)
    return out


def roll_up(cats: list, counts: dict) -> dict:
    """Число товаров с учётом всех подкатегорий."""
    by_id = {c.id: c for c in cats}
    total = dict(counts)
    for c in cats:
        n = counts.get(c.id)
        if n:
            for a in ancestors(c, by_id):
                total[a.id] = total.get(a.id, 0) + n
    return total


def depth(c, by_id: dict) -> int:
    return 1 + len(ancestors(c, by_id))


def height(cid: int | None, cats: list) -> int:
    """Сколько уровней занимает ветка, начиная с этой категории (лист — 1)."""
    kids = [c for c in cats if c.parent_id == cid]
    return 1 + max((height(k.id, cats) for k in kids), default=0)
