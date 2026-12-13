"""Собирает фото-базу каталога из выбранных кандидатов.

Вход:  <work>/candidates.json, picks.json (key -> индекс кандидата), прайс .xls
Выход: <out>/photos/<key>.jpg        — исходное фото 960px (для pipeline WebP/AVIF на бэкенде)
       <out>/cards/<key>-light.svg  — фирменная карточка, светлая тема
       <out>/cards/<key>-dark.svg   — фирменная карточка, тёмная тема
       <out>/manifest.json          — позиции прайса -> изображения, лицензии
       <out>/CREDITS.md             — атрибуция авторов (обязательна для CC BY / CC BY-SA)
       <out>/index.html             — галерея для просмотра
"""
import base64, html, json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from species import SPECIES, COLOR_WORDS, image_key
from xlsread import read

UA = "flower-catalog-image-builder/1.0 (catalog placeholder images)"
work, out, xls = sys.argv[1], sys.argv[2], sys.argv[3]
cands = json.load(open(os.path.join(work, "candidates.json")))
picks = json.load(open(os.path.join(os.path.dirname(__file__), "picks.json")))

COLOR_HEX = {"white": "#F4F1EC", "red": "#B3122E", "pink": "#E98AA8", "yellow": "#F2C230", "green": "#9CC26B",
             "blue": "#5B7FD6", "lilac": "#A57BC8", "peach": "#F4A988", "orange": "#EF7D2D"}
THEMES = {
    "light": dict(bg="#FBF7F5", title="#5A0F24", sub="#8C5A66", line="#E9D9DD", pill="#6E1230", pilltx="#FFF6F7", ring="#EADDE1"),
    "dark":  dict(bg="#1B1013", title="#F6E7EB", sub="#C59AA6", line="#3A2228", pill="#8E1B3D", pilltx="#FFF1F4", ring="#3A2228"),
}

def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
                return r.read()
        except Exception:
            if i == 3: raise
            time.sleep(3 * (i + 1))

def esc(s): return html.escape(s, quote=True)

def card_svg(key, jpg, theme):
    t = THEMES[theme]
    sp, _, color = key.partition("__")
    name, category, _ = SPECIES[sp]
    b64 = base64.b64encode(jpg).decode()
    sub = COLOR_WORDS[color][0] if color else ""  # без цвета — подписи нет (не придумываем характеристик)
    dot = f'<circle cx="64" cy="900" r="11" fill="{COLOR_HEX[color]}" stroke="{t["ring"]}" stroke-width="3"/>' if color else ""
    subx = 86 if color else 56
    # Длинные названия уменьшаем, чтобы влезали в ширину карточки
    fs = 54 if len(name) <= 18 else (46 if len(name) <= 24 else 40)
    pillw = 36 + int(len(category) * 15.5)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 800 1000" width="800" height="1000">
<defs>
 <clipPath id="c"><rect x="24" y="24" width="752" height="752" rx="30"/></clipPath>
 <filter id="g" color-interpolation-filters="sRGB">
  <feColorMatrix type="saturate" values="1.08"/>
  <feComponentTransfer><feFuncR type="linear" slope="1.04" intercept="0.004"/><feFuncG type="linear" slope="1.02"/><feFuncB type="linear" slope="0.98"/></feComponentTransfer>
 </filter>
 <radialGradient id="v" cx="50%" cy="45%" r="75%"><stop offset="62%" stop-color="#3B0716" stop-opacity="0"/><stop offset="100%" stop-color="#3B0716" stop-opacity="0.38"/></radialGradient>
 <linearGradient id="b" x1="0" y1="0" x2="0" y2="1"><stop offset="70%" stop-color="#3B0716" stop-opacity="0"/><stop offset="100%" stop-color="#3B0716" stop-opacity="0.28"/></linearGradient>
</defs>
<rect width="800" height="1000" rx="40" fill="{t["bg"]}"/>
<g clip-path="url(#c)">
 <image x="24" y="24" width="752" height="752" preserveAspectRatio="xMidYMid slice" filter="url(#g)" xlink:href="data:image/jpeg;base64,{b64}"/>
 <rect x="24" y="24" width="752" height="752" fill="url(#v)"/>
 <rect x="24" y="24" width="752" height="752" fill="url(#b)"/>
</g>
<rect x="24.5" y="24.5" width="751" height="751" rx="30" fill="none" stroke="#FFFFFF" stroke-opacity="0.14"/>
<rect x="48" y="48" width="{pillw}" height="52" rx="26" fill="{t["pill"]}" fill-opacity="0.92"/>
<text x="{48 + pillw / 2}" y="82" text-anchor="middle" font-family="Inter, 'Segoe UI', Roboto, Arial, sans-serif" font-size="25" font-weight="600" letter-spacing="0.4" fill="{t["pilltx"]}">{esc(category)}</text>
<text x="56" y="{876 if not color else 856}" font-family="'Playfair Display', 'Cormorant Garamond', Georgia, 'Times New Roman', serif" font-size="{fs}" font-weight="700" fill="{t["title"]}">{esc(name)}</text>
{dot}<text x="{subx}" y="908" {'display="none"' if not sub else ''} font-family="Inter, 'Segoe UI', Roboto, Arial, sans-serif" font-size="26" fill="{t["sub"]}">{esc(sub)}</text>
<line x1="56" y1="944" x2="744" y2="944" stroke="{t["line"]}" stroke-width="2"/>
<text x="56" y="976" font-family="Inter, 'Segoe UI', Roboto, Arial, sans-serif" font-size="18" font-weight="600" letter-spacing="3" fill="{t["sub"]}">ЦВЕТОМАНИЯ · АКТУАЛЬНЫЙ ПРАЙС</text>
<path d="M728 962c6-10 16-10 16-20 0-6-4-10-9-10-4 0-6 2-7 5-1-3-3-5-7-5-5 0-9 4-9 10 0 10 10 10 16 20z" fill="{t["pill"]}"/>
</svg>'''

def pick(key):
    """Выбранный кандидат: индекс в своём списке или ссылка 'другой_ключ:индекс'."""
    v = picks[key]
    if isinstance(v, str):
        src, _, i = v.partition(":")
        return cands[src][int(i)]
    return cands[key][v]


def build(key):
    c = pick(key)
    url = re.sub(r"/\d+px-", "/960px-", c["thumb"])
    path = os.path.join(out, "photos", f"{key}.jpg")
    if not os.path.exists(path):
        open(path, "wb").write(get(url))
    jpg = open(path, "rb").read()
    for th in THEMES:
        open(os.path.join(out, "cards", f"{key}-{th}.svg"), "w").write(card_svg(key, jpg, th))
    return key

def parse_price(path):
    rows = {}
    for (r, cidx), v in read(path)["TDSheet"].items(): rows.setdefault(r, {})[cidx] = v
    date = next((v for r in rows.values() for v in r.values() if isinstance(v, str) and "ПРАЙС" in v), "")
    items, group = [], None
    for r in sorted(rows):
        row = rows[r]
        code, name = row.get(1), row.get(2)
        if code in (None, "") and isinstance(name, str) and name.strip():
            group = name.strip(); continue
        # товарная строка: код, название и числовая цена (шапка «ПРАЙС - ЛИСТ» тоже имеет число в колонке кода)
        if isinstance(code, float) and isinstance(name, str) and isinstance(row.get(4), float):
            items.append(dict(code=str(int(code)), name=" ".join(name.split()), group=group,
                              pack_qty=row.get(3), price_per_stem=row.get(4), price_per_pack=row.get(5)))
    return date, items

if __name__ == "__main__":
    for d in ("photos", "cards"): os.makedirs(os.path.join(out, d), exist_ok=True)
    date, items = parse_price(xls)
    # Ключ позиции: цветовой вариант, если он выбран, иначе фото вида
    used = set()
    for it in items:
        sp, color, k = image_key(it["name"])
        used.add(k if k in picks else sp)
    missing = sorted(k for k in used if k not in picks)
    if missing:
        sys.exit(f"нет выбранного фото для: {missing}")
    keys = sorted(used)
    with ThreadPoolExecutor(3) as ex:
        for k in ex.map(build, keys): pass
    images = {}
    for k in keys:
        c = pick(k); sp, _, color = k.partition("__")
        images[k] = dict(species=sp, title=SPECIES[sp][0], category=SPECIES[sp][1], color=color or None,
                         photo=f"photos/{k}.jpg", card_light=f"cards/{k}-light.svg", card_dark=f"cards/{k}-dark.svg",
                         source=c["page"], author=c["artist"], license=c["license"], license_url=c["license_url"])
    for it in items:
        sp, color, k = image_key(it["name"])
        if k not in images: k = sp  # цветовой вариант не выбран — берём фото вида
        it.update(image_key=k, category=SPECIES[sp][1], is_placeholder=True)
    json.dump(dict(price_title=date, generated=time.strftime("%Y-%m-%d"), images=images, items=items),
              open(os.path.join(out, "manifest.json"), "w"), ensure_ascii=False, indent=1)
    with open(os.path.join(out, "CREDITS.md"), "w") as f:
        f.write("# Авторы фотографий\n\nФото с Wikimedia Commons под свободными лицензиями. "
                "Для CC BY и CC BY-SA указание автора и лицензии обязательно (например, на странице «О фото» на сайте).\n\n")
        f.write("| Изображение | Автор | Лицензия | Источник |\n|---|---|---|---|\n")
        for k, im in images.items():
            f.write(f"| {k} | {im['author'].replace('|', '/') or '—'} | [{im['license']}]({im['license_url']}) | [Commons]({im['source']}) |\n")
    # галерея для просмотра
    by_key = {}
    for it in items: by_key.setdefault(it["image_key"], []).append(it)
    cells = []
    for k in keys:
        n = len(by_key.get(k, []))
        cells.append(f'<figure><img loading="lazy" src="cards/{k}-light.svg" alt="{esc(images[k]["title"])}">'
                     f'<img loading="lazy" class="dk" src="cards/{k}-dark.svg" alt="">'
                     f'<figcaption><b>{k}</b> · позиций в прайсе: {n} · {esc(images[k]["license"])}</figcaption></figure>')
    open(os.path.join(out, "index.html"), "w").write(f'''<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Фото-база каталога — {esc(date)}</title>
<style>body{{margin:0;font:15px/1.4 system-ui,sans-serif;background:#F6F0F1;color:#3a1520}}h1{{font:700 28px Georgia,serif;color:#5A0F24;margin:24px}}
p{{margin:0 24px 16px}}.g{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:16px;padding:0 24px 40px}}
figure{{margin:0}}img{{width:100%;display:block;border-radius:16px;box-shadow:0 4px 18px rgba(90,15,36,.12)}}.dk{{display:none}}
figcaption{{font-size:12px;color:#8C5A66;margin-top:6px}}body.d{{background:#120A0C;color:#eee}}body.d .dk{{display:block}}body.d img:not(.dk){{display:none}}
button{{margin:0 24px 16px;padding:8px 16px;border:0;border-radius:20px;background:#6E1230;color:#fff;cursor:pointer}}</style></head>
<body><h1>Фото-база каталога</h1><p>{esc(date)} · {len(items)} позиций · {len(keys)} изображений</p>
<button onclick="document.body.classList.toggle('d')">Светлая / тёмная тема</button><div class="g">{"".join(cells)}</div></body></html>''')
    print("images", len(images), "items", len(items))
