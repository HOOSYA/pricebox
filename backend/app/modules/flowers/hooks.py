"""Модуль «Цветы»: что он добавляет в ядро. Ядро находит этот файл само (app.modules — точки встраивания)."""
from types import SimpleNamespace

from app.catalog.text import norm
from app.modules.flowers import names as fl

# Слова интерфейса и бота: стебли и банчи вместо штук и упаковок
VOCAB = {
    "unit": ["стебель", "стебля", "стеблей"],
    "per_unit": "стебель",
    "unit_short": "ст.",
    "price_per_unit": "Цена за стебель",
    "icon": "flower",
    "units": {"stem": "стебель (шт.)", "bunch": "банч", "pack": "упаковка", "piece": "штука"},
    "packs": {"bunch": {"name": "банч", "in": "банче", "for": "банч", "short": "банч", "forms": ["банч", "банча", "банчей"]}},
    "length": "Длина стебля",
    "kind": "Вид", "kind_hint": "Роза",
    "variety": "Сорт", "variety_short": "Сорт", "variety_hint": "Red Piano",
    "country_hint": "Эквадор",
    "pack_qty": "Разбанчовка, шт. в упаковке", "pack_qty_short": "Разбанчовка",
    "empty_cart": "Добавьте цветы из каталога",
    "claim_hint": "Цветы пришли плохие, недовложение, пересорт — сообщите с фото",
}

# Тексты бота по умолчанию с цветочными эмодзи и примерами; правки компании в редакторе — сильнее
BOT_TEXTS = {
    'menu.catalog': '🌷 Открыть каталог',
    'menu.open_price': '🌷 Открыть прайс',
    'menu.all_new': '🌷 Все новинки в прайсе',
    'start.message': '🌸 <b>{company}</b>{tagline}\n\nЗдравствуйте, {name}!\n\n{price}\n\nФото, цены и наличие — в каталоге. Соберите заказ, и менеджер свяжется с вами.\n\n<i>Ищете что-то конкретное? Просто напишите название цветка.</i>',
    'reply.no_orders': 'Заказов пока нет. Откройте прайс и соберите первый 🌸',
    'reply.not_found': 'По запросу «{q}» ничего нет в актуальном прайсе.\nПопробуйте короче — например «роза 60» — или спросите менеджера.',
    'reply.no_new': 'В этом поступлении новинок нет — загляните в прайс 🌷',
    'order.done_rate': 'Заказ <b>№{number}</b> завершён. Спасибо!\nОцените, пожалуйста, заказ — это помогает нам работать лучше. Если что-то не так с цветами, напишите в чат заказа.',
    'price.new': '🌸 <b>Новое поступление от {date}</b>\n\n{count} позиций в актуальном прайсе{new}.\nЦены и наличие уже обновлены.',
    'price.btn': '🌷 Смотреть прайс',
    'bot.about': '🌸 Оптовые срезанные цветы — актуальный прайс с фото, ценами и наличием.\n\n• Свежие поступления и новинки\n• Заказ в пару касаний\n• Связь с менеджером прямо в чате',
    'bot.short': 'Оптовый прайс на цветы: фото, цены, заказ в пару касаний',
    'max.welcome': '🌸 <b>{company}</b>{tagline}\n\nАктуальный прайс с фото и ценами — на сайте. Соберите заказ, и менеджер свяжется с вами.',
}


OWN_GROUP = {"экзотика", "зелень"}


def _classify(name: str, full: str) -> tuple[str | None, str | None, str | None]:
    """Вид, его название и ключ фото из справочника видов: сначала по названию, потом с группой прайса."""
    # Строка со своей группой («экзотика каланхое») — группу над ней не подмешиваем: в прайсе экзотика иногда
    # стоит сразу под «роза экуанрос премиум» без своего заголовка, и каланхое становилось розой.
    own = bool(set(norm(name).split()) & OWN_GROUP)
    species = fl.classify(name) or (None if own else fl.classify(full))
    sp_key, _, img = fl.image_key(name)
    if not sp_key and not own:
        sp_key, _, img = fl.image_key(full)
    return species, (fl.SPECIES[species][0] if species else None), img


def _color(name: str) -> str | None:
    c = fl.detect_color(name)
    return fl.COLOR_WORDS[c][0] if c else None


# Разбор строки цветочного прайса (вызывает app.pricing.normalize)
PARSE = SimpleNamespace(
    expand=fl.expand,                        # «хриз куст» → «хризантема кустовая»
    length_from_name=fl.length_from_name,    # «ATOMIC 50» → длина стебля 50
    classify=_classify,
    color=_color,
    group_noise={"экзотика", "зелень"},      # служебные слова групп цветочного прайса
    unit_without_pack="stem",                # без разбанчовки цена — за стебель
    title_with_length=True,                  # «Роза Atomic 50 см»
    category_path=fl.category_path,          # вид → подкатегория дерева
)


async def on_enable(db, tenant) -> None:
    """Стартовое дерево категорий цветочного опта (существующие категории не дублируются)."""
    from sqlalchemy import select

    from app.models import Category
    from app.modules.flowers.catalog import ensure_tree

    cats = list((await db.execute(select(Category).where(Category.tenant_id == tenant.id))).scalars())
    await ensure_tree(db, tenant, cats, log=lambda *_: None)


HOOKS = {
    "vocab": VOCAB,
    "bot_texts": BOT_TEXTS,
    "parse": PARSE,
    "on_enable": on_enable,
    "preset": {"title": "Цветы", "text": "Справочник видов и фото-база, цена за стебель, банчи, длина стебля, готовые категории"},
}
