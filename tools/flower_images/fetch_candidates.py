"""Ищет фото-кандидаты на Wikimedia Commons для каждого ключа изображения.

Сохраняет candidates.json и превью (320px) в out/previews/<key>/N.jpg для ручного отбора.
Только свободные лицензии без NC/ND (CC0, PD, CC BY, CC BY-SA).
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from species import SPECIES, COLORS, COLOR_WORDS

UA = "flower-catalog-image-builder/1.0 (catalog placeholder images)"
API = "https://commons.wikimedia.org/w/api.php"
OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
BAD = re.compile(r"herbar|illustrat|drawing|botanical_plate|stamp|map|diagram|\.svg|seed_|pollen|microscop|sketch|painting|köhler|kohler|curtis|line_art", re.I)

def get(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=40) as r:
                time.sleep(0.6)  # вежливая пауза между запросами
                return r.read()
        except Exception as e:
            if i == tries - 1: raise
            wait = 30 * (i + 1) if "429" in str(e) else 3 * (i + 1)
            print("  retry", i, e, "sleep", wait, flush=True)
            time.sleep(wait)

def license_ok(lic):
    l = (lic or "").lower()
    if "nc" in l.split("-") or " nc" in l or "-nc" in l or "-nd" in l or " nd" in l: return False
    return any(x in l for x in ("cc0", "public domain", "pd", "cc by"))

def search(q, n=30):
    params = dict(action="query", format="json", generator="search", gsrnamespace=6, gsrlimit=n,
                  gsrsearch=q, prop="imageinfo", iiprop="url|size|mime|extmetadata", iiurlwidth=1280,
                  iiextmetadatafilter="LicenseShortName|Artist|LicenseUrl|Credit")
    d = json.loads(get(API + "?" + urllib.parse.urlencode(params)))
    pages = sorted(d.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    res = []
    for p in pages:
        ii = p["imageinfo"][0]; m = ii.get("extmetadata", {})
        lic = m.get("LicenseShortName", {}).get("value", "")
        w, h = ii["width"], ii["height"]
        if ii["mime"] != "image/jpeg" or min(w, h) < 900 or not (0.55 < w / h < 1.8): continue
        if BAD.search(p["title"]) or not license_ok(lic): continue
        artist = re.sub(r"<[^>]+>", "", m.get("Artist", {}).get("value", "")).strip()
        res.append(dict(title=p["title"], page=ii["descriptionurl"], thumb=ii["thumburl"], width=w, height=h,
                        license=lic, license_url=m.get("LicenseUrl", {}).get("value", ""), artist=artist[:200]))
    return res

# Ручные запросы для ключей, где общий поиск дал мусор (проверено по контактным листам)
OVERRIDES = {
    "rose": ["red roses bouquet", "rose flower close-up", "roses bunch"],
    "rose__pink": ["pink rose flower", "pink roses"],
    "rose__red": ["red rose flower", "red roses"],
    "rose__white": ["white rose flower", "white roses"],
    "rose_spray": ["spray roses", "Rosa floribunda flowers", "spray rose bouquet"],
    "carnation_spray": ["spray carnations", "spray carnation flowers", "Dianthus spray carnation"],
    "chrysanthemum_spray__green": ["green chrysanthemum", "Chrysanthemum Green"],
    "ammi": ["Ammi majus flowers", "Ammi visnaga flowers", "Ammi majus"],
    "gypsophila": ["baby's breath flowers", "Gypsophila paniculata flowers close-up", "Gypsophila bouquet"],
    "solidago": ["Solidago yellow flowers", "goldenrod flowers yellow", "Solidago canadensis flowers"],
}


def queries(key):
    if key in OVERRIDES:
        return [x for q in OVERRIDES[key] for x in (q + " incategory:Quality_images", q)]
    sp, _, color = key.partition("__")
    base = SPECIES[sp][2]
    words = base.split()
    latin = " ".join(words[:2])
    cw = COLOR_WORDS[color][1] if color else ""
    qs = []
    genus = next((w for w in words if w[0].isupper()), words[1] if len(words) > 1 else words[0])
    for q in (f"{base} {cw}", f"{latin} {cw}", f"{genus} {cw} flower"):
        q = q.strip()
        qs += [q + " incategory:Quality_images", q]
    return list(dict.fromkeys(qs))

def run(key):
    seen, cands = set(), []
    for q in queries(key):
        try:
            for c in search(q):
                if c["title"] not in seen:
                    seen.add(c["title"]); c["query"] = q; cands.append(c)
        except Exception as e:
            print("ERR", key, q, e, flush=True)
        if len(cands) >= 6: break
    cands = cands[:6]
    d = os.path.join(OUT, "previews", key)
    if os.path.isdir(d):
        for f in os.listdir(d): os.remove(os.path.join(d, f))
    os.makedirs(d, exist_ok=True)
    for i, c in enumerate(cands):
        url = re.sub(r"/\d+px-", "/330px-", c["thumb"])
        try:
            open(os.path.join(d, f"{i}.jpg"), "wb").write(get(url))
        except Exception as e:
            print("ERR dl", key, i, e, flush=True)
    print(key, len(cands), flush=True)
    return key, cands

if __name__ == "__main__":
    keys = list(SPECIES) + [f"{s}__{c}" for s, cs in COLORS.items() for c in cs]
    only = set(sys.argv[2:])
    force = "--force" in only
    only = {k for k in only if k != "--force"}
    if only: keys = [k for k in keys if k in only]
    path = os.path.join(OUT, "candidates.json")
    allc = json.load(open(path)) if os.path.exists(path) else {}
    for key in keys:
        d = os.path.join(OUT, "previews", key)
        if not force and allc.get(key) and os.path.isdir(d) and len(os.listdir(d)) == len(allc[key]):
            continue  # уже скачано
        k, c = run(key)
        allc[k] = c
        json.dump(allc, open(path, "w"), ensure_ascii=False, indent=1)
