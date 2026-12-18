import aiosmtplib

from app.mailing.service import _short_error


def test_data_reject_is_not_bounce():
    err, gone = _short_error(aiosmtplib.SMTPDataError(550, "spam message rejected"))
    assert not gone and "550" in err and "spam" in err


def test_recipient_unknown_is_bounce():
    e = aiosmtplib.SMTPRecipientRefused(550, "user unknown", "a@b.ru")
    assert _short_error(e) == ("Адрес не существует", True)
    assert _short_error(aiosmtplib.SMTPRecipientsRefused([e]))[1]


def test_temporary_and_network():
    assert not _short_error(aiosmtplib.SMTPRecipientRefused(450, "try later", "a@b.ru"))[1]
    assert "Нет связи" in _short_error(aiosmtplib.SMTPConnectError("refused"))[0]
