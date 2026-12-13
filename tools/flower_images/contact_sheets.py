"""Контактные листы для ручного отбора: по строке на ключ, до 6 превью с номерами.

python contact_sheets.py <work_dir> [keys...]  → <work_dir>/sheets/sheet_NN.jpg
"""
import json, os, sys
from PIL import Image, ImageDraw, ImageFont, ImageOps

work = sys.argv[1]
only = sys.argv[2:]
cands = json.load(open(os.path.join(work, "candidates.json")))
keys = [k for k in (only or sorted(cands)) if cands.get(k)]
CELL, LABEL, PER = 180, 150, 6
out = os.path.join(work, "sheets"); os.makedirs(out, exist_ok=True)
try:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 15)
except OSError:
    font = ImageFont.load_default()

for n in range(0, len(keys), PER):
    chunk = keys[n:n + PER]
    sheet = Image.new("RGB", (LABEL + 6 * CELL, len(chunk) * CELL), "white")
    d = ImageDraw.Draw(sheet)
    for r, k in enumerate(chunk):
        y = r * CELL
        d.text((6, y + 8), k.replace("__", "\n"), fill="black", font=font)
        for i in range(len(cands[k])):
            p = os.path.join(work, "previews", k, f"{i}.jpg")
            if not os.path.exists(p):
                continue
            try:
                im = ImageOps.fit(Image.open(p).convert("RGB"), (CELL - 6, CELL - 6))
            except Exception:
                continue
            sheet.paste(im, (LABEL + i * CELL + 3, y + 3))
            d.rectangle((LABEL + i * CELL + 3, y + 3, LABEL + i * CELL + 26, y + 24), fill="black")
            d.text((LABEL + i * CELL + 9, y + 5), str(i), fill="white", font=font)
    sheet.save(os.path.join(out, f"sheet_{n // PER:02d}.jpg"), quality=80)
    print(os.path.join(out, f"sheet_{n // PER:02d}.jpg"), chunk)
