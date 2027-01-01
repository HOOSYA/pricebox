from datetime import date

import pytest
from fastapi import HTTPException

from app.orders.delivery import check_date, settings_of


class T:
    def __init__(self, s):
        self.settings = s


def test_defaults_all_days():
    t = T({})
    assert settings_of(t)["days"]["internal"] == list(range(7))
    check_date(t, "internal", None)  # все дни — дата не обязательна
    check_date(t, "internal", date(2027, 1, 3))


def test_restricted_days():
    t = T({"delivery": {"days": {"internal": [1, 3]}, "pickup_address": "Склад"}})  # вт, чт
    check_date(t, "internal", date(2027, 1, 5))  # вторник
    with pytest.raises(HTTPException) as e:
        check_date(t, "internal", date(2027, 1, 4))  # понедельник
    assert "вт, чт" in e.value.detail
    with pytest.raises(HTTPException):
        check_date(t, "internal", None)  # дни ограничены — дата обязательна
    check_date(t, "pickup", date(2027, 1, 4))  # у самовывоза ограничений нет


def test_disabled_type():
    t = T({"delivery": {"days": {"external": []}}})
    assert settings_of(t)["enabled"]["external"] is False
    with pytest.raises(HTTPException):
        check_date(t, "external", date(2027, 1, 4))
