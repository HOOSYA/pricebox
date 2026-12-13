"""Свой сертификат для HTTPS: проверка перед загрузкой (формат, ключ, домен, wildcard, срок) и конфигурация Caddy."""
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import HTTPException

from app.core.site import caddy_config, clean_domain, parse_own


def make(names: list[str], days: int = 90, key=None):
    key = key or ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
            .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")]))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=2)).not_valid_after(now + timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    kpem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
    return pem, kpem


def err(fn) -> str:
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value.detail


def test_exact_and_wildcard():
    c, k = make(["price.company.ru"])
    assert parse_own(c, k, "price.company.ru") > datetime.now(timezone.utc)
    c, k = make(["*.company.ru", "company.ru"])
    parse_own(c, k, "price.company.ru")
    parse_own(c, k, "company.ru")
    assert "а не на" in err(lambda: parse_own(c, k, "a.price.company.ru"))  # wildcard — один уровень


def test_rejects():
    c, k = make(["price.company.ru"])
    _, other = make(["price.company.ru"])
    assert "не от этого" in err(lambda: parse_own(c, other, "price.company.ru"))
    assert "а не на" in err(lambda: parse_own(c, k, "shop.other.ru"))
    assert "не читается" in err(lambda: parse_own("мусор", k, "price.company.ru"))
    assert "Ключ не читается" in err(lambda: parse_own(c, "мусор", "price.company.ru"))
    old, ok = make(["price.company.ru"], days=-1)
    assert "истёк" in err(lambda: parse_own(old, ok, "price.company.ru"))


def test_domain_clean():
    assert clean_domain("https://Price.Company.ru/catalog") == "price.company.ru"
    assert clean_domain("цены.рф") == "xn--e1aqzw.xn--p1ai"
    assert "Домен" in err(lambda: clean_domain("not a domain"))


def test_caddy_config(monkeypatch):
    monkeypatch.setattr("app.core.site._key", lambda st: "KEY")
    off = caddy_config({"domain": "price.company.ru", "https": False})
    assert set(off["apps"]["http"]["servers"]) == {"plain"} and off["admin"]["listen"] == "0.0.0.0:2019"
    auto = caddy_config({"domain": "price.company.ru", "https": True, "mode": "auto"})
    assert "tls" not in auto["apps"] and "automatic_https" not in auto["apps"]["http"]["servers"]["secure"]
    own = caddy_config({"domain": "price.company.ru", "https": True, "mode": "own", "cert": "CERT", "key": "x"})
    assert own["apps"]["tls"]["certificates"]["load_pem"][0] == {"certificate": "CERT", "key": "KEY", "tags": ["own"]}
    assert own["apps"]["http"]["servers"]["secure"]["automatic_https"] == {"skip_certificates": ["price.company.ru"]}
