"""Разбор каталога Crocus (Florishop) по сохранённым кускам ответов сайта — без сети."""
import os

from app.suppliers import crocus as c

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "crocus")


def read(name: str) -> str:
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def test_sections_and_cut_filter():
    secs = {s["key"]: s for s in c.parse_sections(read("home.html"))}
    assert {"12/FLDAY", "14/11", "BLDOZ_/BLDOZ", "PLANTS/FLPL"} <= set(secs)
    assert secs["12/FLDAY"]["top_name"].startswith("Floriay/clock presale")
    assert secs["14/11"]["top_name"] == "Multi-brand"
    cut = {k for k, s in secs.items() if c.is_cut_section(s["groep"], s["name"], s["top_name"])}
    assert "12/FLDAY" in cut and "14/11" in cut and "BLDOZ_/BLDOZ" in cut
    assert not any(k.startswith("PLANTS/") for k in cut)


def test_group_menu():
    menu = c.parse_group_menu(read("section_menu.html"))
    assert set(menu) == {"6", "36", "P68", "62"}  # без «Все группы»
    assert menu["36"]["name"] == "Diversen Bessen"  # буквица меню склеена
    assert menu["6"]["name"] == "Анемоны"
    assert menu["6"]["cut"] and menu["36"]["cut"]  # 103… луковичные, 107… зелень
    assert not menu["P68"]["cut"]  # 316… венки
    assert not menu["62"]["cut"]  # 110… декор
    assert c.is_cut_artgrp("1010000G") and not c.is_cut_artgrp("10799901")


def test_module_cards():
    items = c.parse_module_items(read("module_fragment.html"))
    assert [i["id"] for i in items] == ["40315217", "40323146", "40333854"]
    a = items[0]
    assert a["name"] == "Acacia Bl B Purp Bs"
    assert a["photo"].startswith("https://image.floriday.io/")
    assert (a["packs"], a["per_pack"], a["stems"]) == (4, 10, 40)
    assert a["length_cm"] == 60 and a["weight_g"] == 200
    assert a["grower"] == "Goedegebuure Naturals"
    assert a["country"] == "IT" and a["quality"] == "A1"
    assert a["price"] == 2.8 and a["currency"] == "EUR" and not a["price_hidden"]
    assert a["price_tiers"] == [{"min_qty": 10, "unit": "stks", "price": 2.8, "text": "≥ 10 stks € 2,80"}]
    hidden = items[1]  # «-,--» — цену без входа не показывают
    assert hidden["price"] is None and hidden["price_hidden"]
    assert all(i["price"] != 99.99 for i in items)  # блок «купить» с дублем не разбираем


def test_grouping_carries_group_between_fragments():
    first, cur = c.parse_grouping(read("grouping_fragment.html"))
    assert first["40309267"] == {"group_code": "36", "group": "Diversen Bessen",
                                 "name": "Ligustrum Libelle Black", "length": "80cm"}
    assert first["40309569"]["group_code"] == "P68"
    assert cur == ("P68", "Herfst")
    second, cur2 = c.parse_grouping(read("grouping_fragment2.html"), cur)
    assert second and all(v["group_code"] == "P68" for v in second.values())
    assert cur2 == cur
    orphan, _ = c.parse_grouping(read("grouping_fragment2.html"))
    assert all(v["group_code"] is None for v in orphan.values())


def test_numbers():
    assert c.parse_number("3,15") == 3.15
    assert c.parse_number("€ 1.234,50") == 1234.5
    assert c.parse_number("-,--") is None
    assert c.parse_int("60 cm") == 60
