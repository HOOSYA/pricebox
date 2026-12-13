#!/usr/bin/env python3
"""Ключи платных модулей Прайсбокса. Запускать ТОЛЬКО на своём компьютере, не на серверах клиентов и не на сервере
разработки: закрытый ключ издателя не должен покидать ваш компьютер (лучше — ещё и копия на флешке/в менеджере паролей).

Нужен Python 3.10+ и пакет cryptography:  pip install cryptography

1) Один раз — создать пару ключей:
     python3 license_tool.py keygen ~/pricebox-publisher.pem
   Спросит пароль для файла. Напечатает ОТКРЫТЫЙ ключ — его вставляют в backend/app/core/license.py (PUBLIC_KEYS).
   Открытый ключ не секрет: им можно только проверить ключ, но не выпустить.

2) Выпустить ключ клиенту:
     python3 license_tool.py issue ~/pricebox-publisher.pem --to "ООО Ромашка" --modules onec,flowers \\
         --install 3F9A1C2B7D10 [--exp 2027-12-31]
   --install — ID установки клиента (он видит его в Настройки → Модули); «*» — подходит к любой установке.
   Без --exp ключ бессрочный. Напечатанную строку «PB1.…» отправьте клиенту — он вставит её на странице модулей.

3) Проверить, что внутри ключа:
     python3 license_tool.py show PB1.…
"""
import argparse
import base64
import getpass
import json
import secrets
import sys
from datetime import date

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PREFIX = "PB1"


def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def load(path: str) -> Ed25519PrivateKey:
    data = open(path, "rb").read()
    pw = getpass.getpass("Пароль файла ключа: ").encode() or None
    return serialization.load_pem_private_key(data, password=pw)


def public_b64(k: Ed25519PrivateKey) -> str:
    return base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def keygen(a):
    import os

    if os.path.exists(a.file):
        sys.exit(f"Файл {a.file} уже есть — не перезаписываю (иначе выданные ключи перестанут проверяться)")
    pw = getpass.getpass("Придумайте пароль для файла ключа: ")
    if pw != getpass.getpass("Повторите пароль: "):
        sys.exit("Пароли не совпали")
    k = Ed25519PrivateKey.generate()
    enc = serialization.BestAvailableEncryption(pw.encode()) if pw else serialization.NoEncryption()
    fd = os.open(a.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc))
    print(f"Закрытый ключ сохранён: {a.file} — храните его только у себя и сделайте резервную копию.")
    print("Открытый ключ (вставить в backend/app/core/license.py → PUBLIC_KEYS):")
    print(public_b64(k))


def issue(a):
    k = load(a.file)
    mods = [m.strip() for m in a.modules.split(",") if m.strip()]
    if not mods:
        sys.exit("Укажите модули: --modules onec,flowers")
    if a.exp:
        date.fromisoformat(a.exp)  # проверка формата ГГГГ-ММ-ДД
    data = {"v": 1, "id": secrets.token_hex(4), "to": a.to, "modules": mods, "install": a.install,
            "exp": a.exp or None, "iat": date.today().isoformat()}
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    print(f"{PREFIX}.{b64e(body)}.{b64e(k.sign(body))}")
    print(f"(для учёта: id {data['id']}, {a.to}, модули {', '.join(mods)}, установка {a.install}, "
          f"{'до ' + a.exp if a.exp else 'бессрочно'})", file=sys.stderr)


def show(a):
    parts = a.key.strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        sys.exit("Это не ключ модуля")
    print(json.dumps(json.loads(b64d(parts[1])), ensure_ascii=False, indent=2))


p = argparse.ArgumentParser(description="Ключи платных модулей Прайсбокса")
sp = p.add_subparsers(dest="cmd", required=True)
x = sp.add_parser("keygen", help="создать пару ключей издателя (один раз)")
x.add_argument("file")
x.set_defaults(fn=keygen)
x = sp.add_parser("issue", help="выпустить ключ клиенту")
x.add_argument("file")
x.add_argument("--to", required=True, help="кому: название компании")
x.add_argument("--modules", required=True, help="ключи модулей через запятую")
x.add_argument("--install", required=True, help="ID установки клиента или *")
x.add_argument("--exp", help="действует до ГГГГ-ММ-ДД (без — бессрочно)")
x.set_defaults(fn=issue)
x = sp.add_parser("show", help="показать, что внутри ключа")
x.add_argument("key")
x.set_defaults(fn=show)
a = p.parse_args()
a.fn(a)
