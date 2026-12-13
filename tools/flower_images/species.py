"""Справочник видов живёт в бэкенде (app/modules/flowers/species.py) — здесь только реэкспорт для скриптов фото-базы."""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
from app.modules.flowers.species import *  # noqa: E402,F401,F403
from app.modules.flowers.species import COLOR_PATTERNS, COLOR_WORDS, COLORS, RULES, SPECIES, classify, detect_color, image_key  # noqa: E402,F401
