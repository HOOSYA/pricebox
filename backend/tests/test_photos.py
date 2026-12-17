"""Тот же сорт для фото: линейка поставщика не важна, сборные «микс» — различаются."""
from app.catalog.photos import family_key
from app.models import Product


def P(line: str, variety: str, species: str = "rose") -> Product:
    return Product(title="x", attributes={"species": species, "line": line, "variety_norm": variety})


def test_line_ignored_for_variety():
    assert family_key(P("роза экуанрос", "кахала")) == family_key(P("роза экуанрос премиум", "кахала"))
    assert family_key(P("роза экуанрос", "кахала 60")) == family_key(P("роза стар розес", "кахала 40"))


def test_mix_and_species_differ():
    assert family_key(P("роза импорт", "микс")) != family_key(P("роза терра", "микс"))
    assert family_key(P("", "кахала")) != family_key(P("", "кахала", species="tulip"))
