"""Витрина новинок: в каком порядке показывать новые позиции (сайт, бот, рассылка).

По алфавиту наверх попадали одни амариллисы. Вместо этого — «по кругу»:
1. по одной позиции каждого вида (роза, эустома, амариллис…), затем второй круг и т. д.;
2. внутри вида сначала разные сорта, а не один сорт в разных длинах;
3. в каждом круге — сначала позиции с настоящим фото, затем виды с бо́льшим поступлением;
4. при равенстве — стабильное «перемешивание» по прайсу: в одном прайсе порядок один и тот же,
   в следующем — другой, так что одни и те же позиции не залипают наверху.

Без модуля «Цветы» вид — первое слово названия, сорт — название целиком.
"""
from sqlalchemy import case, exists, func, select

from app.models import PriceItem, Product, ProductImage


def rank(version_id: int):
    """Подзапрос (pid, rn, ph, gs, h) для позиций прайса; присоединяйте по pid == Product.id."""
    g = func.coalesce(func.nullif(func.lower(Product.kind), ""), func.split_part(func.lower(Product.title), " ", 1))
    v = func.coalesce(func.nullif(func.lower(Product.variety), ""), func.lower(Product.title))
    photo = case((exists().where(ProductImage.product_id == Product.id, ProductImage.is_placeholder.is_(False)), 1), else_=0)
    h = func.md5(func.concat(Product.id, ":", PriceItem.version_id))
    inner = (select(PriceItem.product_id.label("pid"), PriceItem.is_new.label("nw"), g.label("g"), photo.label("ph"), h.label("h"),
                    func.row_number().over(partition_by=[PriceItem.is_new, g, v], order_by=[photo.desc(), h]).label("vr"))
             .join(Product, Product.id == PriceItem.product_id)
             .where(PriceItem.version_id == version_id, Product.hidden.is_(False))).subquery()
    return select(
        inner.c.pid, inner.c.ph, inner.c.h,
        func.row_number().over(partition_by=[inner.c.nw, inner.c.g], order_by=[inner.c.vr, inner.c.ph.desc(), inner.c.h]).label("rn"),
        func.count().over(partition_by=[inner.c.nw, inner.c.g]).label("gs"),
    ).subquery()


def order(r) -> list:
    """Новинки сначала, дальше — витринный порядок."""
    return [PriceItem.is_new.desc(), r.c.rn, r.c.ph.desc(), r.c.gs.desc(), r.c.h]
