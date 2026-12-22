"""Crocus (Нидерланды): публичный каталог веб-магазина https://crocusshop.onflorisoft.cloud (платформа Florisoft «Florishop»).

Что отдаёт сайт без входа (проверено 22.12.2026, всё — обычные запросы браузера анонимного посетителя):

* ``GET /`` — главная: меню разделов склада ``/Voorraad/{Groep}/{Voorcod}/ALL___`` и верхние группы меню
  (``tabs-categorieen_{Groep}``: 12 — «Floriday/clock presale», 13 — «Gardeners», 14 — «Multi-brand»,
  ``BLDOZ_`` — коробки от производителей, ``IFB___`` — склад IFB, ``PLANTS`` — растения). Ставит cookie ``FloriSession``.
* ``POST /Florisoft/SetTaal`` (форма ``Talen.Id=ru|en|de|nl|fr``) — язык сессии. Русских названий товаров у
  поставщика нет: в ``ru``/``nl`` приходит его торговое название («Gossipium Hirsutum White 10 Ball»), по-русски
  только подписи и часть названий групп; в ``en``/``de``/``fr`` — стандартное название VBN на этом языке
  («Gossypium Hirsutum White», с сортом в кавычках).
* ``GET /Voorraad/{Groep}/{Voorcod}/ALL___`` — страница раздела (HTML). Из неё берём меню товарных групп:
  главные группы ``/Voorraad/g/v/{Celcod}`` и их коды VBN ``?artgrp=10100101``.
* ``GET /Voorraad/Section/items?itemCount=N&columnCount=1&Groep=&Voorcod=&Celcod=ALL___&Weergave=Module`` (XHR) —
  JSON ``{FragmentCount, FirstView, LastView, DisplayClass, GroupingTypesJsonArray}``: первый и последний «фрагмент»
  списка (по N карточек HTML).
* ``GET /Voorraad/Section/items/Fragments?ids=1&ids=2&itemCount=N&columncount=1&Groep=..`` (XHR) — JSON
  ``[{Id, View}]``: остальные фрагменты.
* ``Weergave`` — вид списка: ``Module`` (карточки: фото, цена, ступени цены, упаковки, остаток, длина, вес, страна,
  качество, производитель…), ``Groepering`` (то же, но с заголовками главных групп — отсюда берём группу товара),
  ``Grid`` (таблица; колонка «Kleur» у Crocus всегда пустая), ``Trader``, ``Comfy``.

Без входа видны товары, цены (EUR), остаток (упаковки × штук), фото. Даты поставки/предпродажи («clock presale»)
анонимно нигде не показываются — их, видимо, видит только клиент со своим графиком поставки.

Что считаем срезкой: все разделы, кроме верхней группы ``PLANTS`` (и разделов с «plant» в названии), а внутри
раздела — главные группы, где есть хотя бы один код VBN ``10…`` (101 срезка, 102 ветки, 103 луковичные,
104 хризантемы, 105 орхидеи, 107 зелень), кроме 10799901 «прочие декор-изделия». Группы только из 110…
(декор, горшки, венки), 2… (комнатные растения), 3… (садовые растения, венки) — отбрасываем.

Вход клиента сюда не встроен. Если владелец захочет цены/даты своего аккаунта Crocus, достаточно передать
``cookie`` (заголовок Cookie из своей вошедшей сессии; в настройках сервера — ``CROCUS_COOKIE``) — клиент пойдёт с ней.
"""
from __future__ import annotations

import asyncio
import html as htmlmod
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

log = logging.getLogger("supplier.crocus")

BASE_URL = "https://crocusshop.onflorisoft.cloud"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
SOURCE = "crocus"
CURRENCIES = {"€": "EUR", "eur": "EUR", "$": "USD", "£": "GBP"}

# Не срезка: верхние группы меню и слова в названии раздела
EXCLUDED_TOP_GROUPS = {"PLANTS"}
EXCLUDED_SECTION_WORDS = ("plant", "planten", "pflanz", "растен")
CUT_ARTGRP_PREFIX = "10"
NON_CUT_ARTGRPS = {"10799901"}  # «Overig Decoratieartikelen»
SPECIAL_CELCODES = {"ALL___", "AAN___", "EXC___", "SUP___", "INT___", "LST___"}


class CrocusError(Exception):
    """Ошибка обращения к сайту Crocus (сеть, ответ не тот, превышен лимит запросов)."""


# ---------------------------------------------------------------- разбор HTML (чистые функции)

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def text(fragment: str | None) -> str:
    """HTML → обычный текст в одну строку."""
    if not fragment:
        return ""
    return _WS.sub(" ", htmlmod.unescape(_TAG.sub(" ", fragment))).strip()


def parse_number(s: str | None) -> float | None:
    """«3,15» / «1.234,50» / «€ 2,80» → число."""
    if not s:
        return None
    m = re.search(r"\d[\d.,\s]*", s)
    if not m:
        return None
    raw = m.group(0).strip().replace(" ", "").replace(" ", "")
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def parse_int(s: str | None) -> int | None:
    m = re.search(r"\d+", s or "")
    return int(m.group(0)) if m else None


def is_cut_section(groep: str, name: str = "", top_name: str = "") -> bool:
    if groep.upper() in EXCLUDED_TOP_GROUPS:
        return False
    low = f"{name} {top_name}".lower()
    return not any(w in low for w in EXCLUDED_SECTION_WORDS)


def is_cut_artgrp(code: str) -> bool:
    return code.startswith(CUT_ARTGRP_PREFIX) and code not in NON_CUT_ARTGRPS


def parse_sections(home_html: str) -> list[dict]:
    """Главная → разделы склада [{groep, voorcod, key, name, top, top_name}] в порядке меню, без повторов."""
    tops: dict[str, str] = {}
    for m in re.finditer(r'id="tabs-categorieen_([^"]+)".*?<a class="opener select"\s*>(.*?)</a>', home_html, re.S):
        tops.setdefault(m.group(1), text(m.group(2)))
    out: dict[str, dict] = {}
    for m in re.finditer(r'<a[^>]*href="/Voorraad/([^/"]+)/([^/"]+)/ALL___"[^>]*>(.*?)</a>', home_html, re.S):
        groep, voorcod = htmlmod.unescape(m.group(1)), htmlmod.unescape(m.group(2))
        key = f"{groep}/{voorcod}"
        name = text(m.group(3))
        if key in out:
            if name and not out[key]["name"]:
                out[key]["name"] = name
            continue
        out[key] = {"groep": groep, "voorcod": voorcod, "key": key, "name": name,
                    "top": groep, "top_name": tops.get(groep, "")}
    return list(out.values())


def parse_group_menu(page_html: str) -> dict[str, dict]:
    """Страница раздела → главные группы {celcod: {name, artgrps: [{code, name}], cut}}."""
    groups: dict[str, dict] = {}
    for m in re.finditer(r'<a href="/Voorraad/[^/"]+/[^/"]+/([^/"?]+)" data-partial>(.*?)</a>', page_html, re.S):
        code = htmlmod.unescape(m.group(1))
        if code in SPECIAL_CELCODES:
            continue
        # буквица алфавитного меню: «<span>A</span>nemone» → «Anemone»
        name = text(re.sub(r"</?span[^>]*>", "", m.group(2)))
        groups.setdefault(code, {"name": name, "artgrps": []})
    for m in re.finditer(r'<a href="/Voorraad/[^/"]+/[^/"]+/([^/"?]+)\?artgrp=(\w+)" data-partial>(.*?)</a>',
                         page_html, re.S):
        code = htmlmod.unescape(m.group(1))
        g = groups.setdefault(code, {"name": "", "artgrps": []})
        if all(a["code"] != m.group(2) for a in g["artgrps"]):
            g["artgrps"].append({"code": m.group(2), "name": text(m.group(3))})
    for g in groups.values():
        # без кодов VBN не судим — оставляем (решит название раздела)
        g["cut"] = (not g["artgrps"]) or any(is_cut_artgrp(a["code"]) for a in g["artgrps"])
    return groups


_ITEM_SPLIT = re.compile(r'<li id="P(\d+)"')
_LABEL_VALUE = re.compile(
    r'<td class="text-clipped extra-label"[^>]*>\s*<span>(.*?)</span>\s*</td>\s*'
    r'<td class="text-clipped extra-value\s*([^"]*)"[^>]*>(.*?)</td>', re.S)
_ROW_KV = re.compile(r'<td>([^<]*)</td>\s*<td colspan="3">\s*<span\s+class="kenmerk-waarde">(.*?)</span>', re.S)
_PHOTO = re.compile(r"data-background-image='url\(\"([^\"]*)\"\)")

KENMERK_KEYS = {  # класс partijkenmerk_* → поле
    "Kolli": "packs", "InhoudKolli": "per_pack", "TotaalStuks": "stems", "Fustcode": "fust",
    "StuksPerLaag": "per_layer", "StuksPerKar": "per_trolley",
}
GROWER_WORDS = ("kweker", "züchter", "zuchter", "grower", "producteur", "производ", "происвод", "селекц")


def _label_field(label: str) -> str | None:
    low = label.lower()
    if "steellengte" in low or "stiell" in low or "stem length" in low or "длина" in low or "lengte" in low:
        return "length"
    if "bundelgewicht" in low:
        return None
    if "gewicht" in low or "weight" in low or "вес" in low or "poids" in low:
        return "weight"
    if "herkomst" in low or "herkunft" in low or "origin" in low or "страна" in low or "origine" in low:
        return "country"
    if "kwaliteitskenmerk" in low:
        return None
    if "kwaliteit" in low or "qualit" in low or "качеств" in low:
        return "quality"
    if "kleur" in low or "farbe" in low or "colo" in low or "цвет" in low or "couleur" in low:
        return "color"
    if "rijpheid" in low or "reife" in low or "maturity" in low:
        return "maturity"
    if "potmaat" in low:
        return "pot_size"
    return None


def parse_module_items(fragment_html: str) -> list[dict]:
    """Фрагмент списка в виде «Module» → карточки товаров (без группы: её даёт вид «Groepering»)."""
    parts = _ITEM_SPLIT.split(fragment_html)
    items = []
    for i in range(1, len(parts) - 1, 2):
        pid, body = parts[i], parts[i + 1]
        card = body.split("item-clicknbuy", 1)[0]
        it: dict[str, Any] = {"id": pid}
        m = re.search(r'<a class="title[^"]*"[^>]*>\s*<span>(.*?)</span>', card, re.S)
        it["name"] = text(m.group(1)) if m else ""
        m = _PHOTO.search(card)
        photo = m.group(1).strip() if m else ""
        it["photo"] = photo if re.match(r"https?://", photo, re.I) else None
        attrs: dict[str, str] = {}
        for lm in _LABEL_VALUE.finditer(card):
            label, cls, val = text(lm.group(1)), lm.group(2), text(lm.group(3))
            km = re.search(r"partijkenmerk_(\w+)", cls)
            if km:
                key = KENMERK_KEYS.get(km.group(1))
                if key:
                    it[key] = parse_int(val)
                attrs[label or km.group(1)] = val
                continue
            if not label or label == " " or not val:
                continue
            attrs[label] = val
            f = _label_field(label)
            if f and f not in it:
                it[f] = val
        for rm in _ROW_KV.finditer(card):
            label, val = text(rm.group(1)), text(rm.group(2))
            if not val:
                continue
            attrs[label] = val
            if any(w in label.lower() for w in GROWER_WORDS):
                it.setdefault("grower", val)
        it["attrs"] = attrs
        it["length_cm"] = parse_int(it.pop("length", None)) if it.get("length") else None
        it["weight_g"] = parse_int(it.pop("weight", None)) if it.get("weight") else None
        # цена: основная + ступени («≥ 10 stks € 2,80»)
        tiers = []
        for tm in re.finditer(r'<div class="staffel-prijs">(.*?)</div>', card, re.S):
            t = text(tm.group(1))
            mm = re.match(r"[≥>=\s]*(\d+)\s*([^\d€$£]*?)\s*([€$£])?\s*([\d.,]+)\s*$", t)
            if mm:
                tiers.append({"min_qty": int(mm.group(1)), "unit": mm.group(2).strip(),
                              "price": parse_number(mm.group(4)), "text": t})
            elif t:
                tiers.append({"min_qty": None, "unit": "", "price": parse_number(t), "text": t})
        it["price_tiers"] = tiers
        price_block = card.split('class="prijs ', 1)[1] if 'class="prijs ' in card else card
        pm = re.search(r'<span class="currency">([^<]*)</span>\s*<span class="bedrag">([^<]*)</span>', price_block)
        if pm:
            it["price"] = parse_number(pm.group(2))  # «-,--» — цена скрыта (только по входу/запросу)
            it["currency"] = CURRENCIES.get(text(pm.group(1)).lower(), text(pm.group(1)) or None)
        else:
            it["price"] = tiers[0]["price"] if tiers else None
            it["currency"] = "EUR" if tiers and "€" in tiers[0]["text"] else None
        it["price_hidden"] = it["price"] is None
        items.append(it)
    return items


_GROUPING_TOKEN = re.compile(
    r'id="partijGroeperingHeaderId_([^"]+)"\s*>\s*<div[^>]*>(.*?)</div>|<li id="P(\d+)"', re.S)


def parse_grouping(fragment_html: str, current: tuple[str, str] | None = None
                   ) -> tuple[dict[str, dict], tuple[str, str] | None]:
    """Фрагмент вида «Groepering» → {id: {group_code, group, name, length}} и последняя открытая группа
    (фрагмент может начинаться с середины группы — тогда группа берётся из предыдущего фрагмента)."""
    out: dict[str, dict] = {}
    tokens = list(_GROUPING_TOKEN.finditer(fragment_html))
    for n, m in enumerate(tokens):
        if m.group(1) is not None:
            current = (htmlmod.unescape(m.group(1)), text(m.group(2)))
            continue
        end = tokens[n + 1].start() if n + 1 < len(tokens) else len(fragment_html)
        seg = fragment_html[m.end():end]
        nm = re.search(r'class="partijkaart-omschrijving">(.*?)</span>', seg, re.S)
        lm = re.search(r'class="primaire-s-kenmerk">(.*?)</span>', seg, re.S)
        out[m.group(3)] = {
            "group_code": current[0] if current else None,
            "group": current[1] if current else None,
            "name": text(nm.group(1)) if nm else "",
            "length": text(lm.group(1)) if lm else "",
        }
    return out, current


# ---------------------------------------------------------------- HTTP-клиент

@dataclass
class FetchStats:
    requests: int = 0
    bytes: int = 0
    errors: list[str] = field(default_factory=list)


class CrocusClient:
    """Вежливый клиент: один запрос за раз, пауза между запросами, повтор с паузой, общий лимит запросов.

    Две сессии сайта: русская (торговые названия, русские подписи и группы) — для карточек, английская — для
    групп и стандартных названий VBN. С ``cookie`` (вошедшая сессия владельца) — одна сессия, язык не трогаем.
    """

    def __init__(self, *, base_url: str = BASE_URL, page_size: int = 200, ids_per_request: int = 3,
                 min_interval: float = 1.0, timeout: float = 60.0, retries: int = 3, max_requests: int = 400,
                 cookie: str = "", proxy: str = "", progress=None):
        self.base_url = base_url.rstrip("/")
        self.page_size = page_size
        self.ids_per_request = ids_per_request
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.max_requests = max_requests
        self.cookie = cookie.strip()
        self.proxy = proxy or None
        self.progress = progress  # async callable(dict) | None
        self.stats = FetchStats()
        self._last = 0.0
        self._lock = asyncio.Lock()
        self._clients: dict[str, httpx.AsyncClient] = {}

    async def __aenter__(self) -> "CrocusClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        for c in self._clients.values():
            await c.aclose()
        self._clients.clear()

    def _client(self, lang: str) -> httpx.AsyncClient:
        key = "auth" if self.cookie else lang
        if key not in self._clients:
            headers = {"User-Agent": USER_AGENT,
                       "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8" if lang == "ru" else "en-US,en;q=0.9"}
            if self.cookie:
                headers["Cookie"] = self.cookie
            self._clients[key] = httpx.AsyncClient(
                base_url=self.base_url, headers=headers, timeout=httpx.Timeout(self.timeout, connect=15.0),
                follow_redirects=True, proxy=self.proxy)
        return self._clients[key]

    async def _request(self, lang: str, method: str, url: str, *, xhr: bool = False, **kw) -> httpx.Response:
        client = self._client(lang)
        headers = kw.pop("headers", {}) or {}
        if xhr:
            headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*",
                       "Referer": self.base_url + "/", **headers}
        last_err: Exception | None = None
        for attempt in range(self.retries):
            async with self._lock:
                if self.stats.requests >= self.max_requests:
                    raise CrocusError(f"превышен лимит запросов ({self.max_requests})")
                wait = self.min_interval - (time.monotonic() - self._last)
                if wait > 0:
                    await asyncio.sleep(wait)
                self.stats.requests += 1
                try:
                    r = await client.request(method, url, headers=headers, **kw)
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    last_err = e
                    r = None
                finally:
                    self._last = time.monotonic()
            if r is not None:
                self.stats.bytes += len(r.content)
                if r.status_code < 400:
                    if "/Account/Login" in str(r.url):
                        raise CrocusError("сайт просит вход (сессия/cookie недействительна)")
                    return r
                last_err = CrocusError(f"HTTP {r.status_code} {url}")
                if r.status_code < 500 and r.status_code != 429:
                    break
            if attempt + 1 < self.retries:  # пауза растёт: 2, 4, 8… с
                await asyncio.sleep(min(30.0, 2.0 * (2 ** attempt)))
        raise CrocusError(f"{method} {url}: {last_err}")

    async def _json(self, lang: str, url: str, params: list | dict) -> Any:
        r = await self._request(lang, "GET", url, params=params, xhr=True)
        try:
            return r.json()
        except ValueError as e:
            raise CrocusError(f"не JSON от {url}") from e

    async def start(self) -> list[dict]:
        """Сессии и язык; возвращает разделы склада с главной."""
        r = await self._request("ru", "GET", "/")
        sections = parse_sections(r.text)
        if not sections:
            raise CrocusError("на главной не найдено разделов склада — изменилась вёрстка сайта?")
        if not self.cookie:
            await self._request("ru", "POST", "/Florisoft/SetTaal", data={"Talen.Id": "ru"}, xhr=True)
            await self._request("en", "GET", "/")
            await self._request("en", "POST", "/Florisoft/SetTaal", data={"Talen.Id": "en"}, xhr=True)
            # английские названия разделов: по ним узнаём предпродажу («clock presale») и растения
            en = {x["key"]: x for x in parse_sections((await self._request("en", "GET", "/")).text)}
            for x in sections:
                e = en.get(x["key"]) or {}
                x["name_en"], x["top_name_en"] = e.get("name", ""), e.get("top_name", "")
        return sections

    async def section_page(self, groep: str, voorcod: str) -> str:
        r = await self._request("ru", "GET", f"/Voorraad/{quote(groep)}/{quote(voorcod)}/ALL___")
        return r.text

    async def section_fragments(self, lang: str, groep: str, voorcod: str, view: str,
                                celcod: str = "ALL___") -> list[str]:
        """Все фрагменты списка раздела по порядку (HTML)."""
        base = {"itemCount": self.page_size, "columnCount": 1, "Groep": groep, "Voorcod": voorcod,
                "Celcod": celcod, "Weergave": view}
        first = await self._json(lang, "/Voorraad/Section/items", base)
        if not isinstance(first, dict) or "FirstView" not in first:
            raise CrocusError(f"{groep}/{voorcod}: неожиданный ответ списка")
        count = int(first.get("FragmentCount") or 0)
        frags: dict[int, str] = {0: str(first.get("FirstView") or "")}
        if count > 1:
            frags[count - 1] = str(first.get("LastView") or "")
        middle = list(range(1, count - 1))
        for i in range(0, len(middle), self.ids_per_request):
            chunk = middle[i:i + self.ids_per_request]
            params = [("ids", n) for n in chunk] + [
                ("itemCount", self.page_size), ("columncount", 1), ("Groep", groep), ("Voorcod", voorcod),
                ("Celcod", celcod), ("Weergave", view)]
            data = await self._json(lang, "/Voorraad/Section/items/Fragments", params)
            for f in data or []:
                if isinstance(f, dict) and f.get("Id") is not None:
                    frags[int(f["Id"])] = str(f.get("View") or "")
            missing = [n for n in chunk if n not in frags]
            if missing:
                self.stats.errors.append(f"{groep}/{voorcod} {view}: не пришли фрагменты {missing}")
        return [frags.get(n, "") for n in range(max(count, 1))]

    async def fetch_cut_flowers(self) -> dict:
        """Весь каталог срезки: {items, sections, stats}."""
        t0 = time.monotonic()
        sections = await self.start()
        cut_sections = [s for s in sections if is_cut_section(
            s["groep"], f'{s["name"]} {s.get("name_en", "")}', f'{s["top_name"]} {s.get("top_name_en", "")}')]
        skipped = [s["key"] for s in sections if s not in cut_sections]
        items: dict[str, dict] = {}
        sec_info = []
        for n, s in enumerate(cut_sections, 1):
            g, v = s["groep"], s["voorcod"]
            if self.progress:
                await self.progress({"section": s["key"], "name": s["name"], "n": n, "of": len(cut_sections),
                                     "requests": self.stats.requests})
            info = {**s, "items": 0, "excluded": 0, "error": None}
            try:
                menu = parse_group_menu(await self.section_page(g, v))
                cards: dict[str, dict] = {}
                for frag in await self.section_fragments("ru", g, v, "Module"):
                    for it in parse_module_items(frag):
                        cards.setdefault(it["id"], it)
                grouping: dict[str, dict] = {}
                group_ok = True
                try:
                    cur = None
                    for frag in await self.section_fragments("en", g, v, "Groepering"):
                        if not frag:
                            cur = None  # пропал фрагмент — не тянем группу через дыру
                            continue
                        part, cur = parse_grouping(frag, cur)
                        grouping.update(part)
                except CrocusError as e:
                    group_ok = False
                    self.stats.errors.append(f"{s['key']}: группы не получены: {e}")
                for pid, it in cards.items():
                    gi = grouping.get(pid) or {}
                    code = gi.get("group_code")
                    mg = menu.get(code or "") or {}
                    if group_ok and code and mg and not mg.get("cut", True):
                        info["excluded"] += 1
                        continue
                    it.update({
                        "source": SOURCE,
                        "section": s["key"], "section_name": s["name"], "top_group": s["top_name"],
                        "presale": "presale" in f'{s["top_name"]} {s.get("top_name_en", "")}'.lower(),
                        "group_code": code, "group": mg.get("name") or gi.get("group") or None,
                        "group_src": gi.get("group") or None,
                        "artgrps": [a["code"] for a in mg.get("artgrps", [])],
                        "name_en": gi.get("name") or None,
                        "length_cm": it.get("length_cm") or parse_int(gi.get("length")),
                        "url": f"{self.base_url}/Voorraad/{quote(g)}/{quote(v)}/ALL___/{pid}",
                    })
                    items.setdefault(f"{s['key']}:{pid}", it)
                    info["items"] += 1
            except CrocusError as e:
                info["error"] = str(e)
                self.stats.errors.append(f"{s['key']}: {e}")
                if "лимит" in str(e):
                    sec_info.append(info)
                    break
            sec_info.append(info)
        return {
            "items": list(items.values()),
            "sections": sec_info,
            "skipped_sections": skipped,
            "stats": {"requests": self.stats.requests, "bytes": self.stats.bytes,
                      "duration_s": round(time.monotonic() - t0, 1), "errors": self.stats.errors,
                      "authenticated": bool(self.cookie)},
        }
