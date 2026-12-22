"""Подписка Web Push: сервер ходит только на серверы push браузеров (защита от SSRF)."""
import pytest

from app.notify.push import push_host_ok


@pytest.mark.parametrize("url", [
    "https://fcm.googleapis.com/fcm/send/abc",
    "https://updates.push.services.mozilla.com/wpush/v2/x",
    "https://web.push.apple.com/QF",
    "https://wns2-db5p.notify.windows.com/w/?token=1",
])
def test_browser_push_ok(url):
    assert push_host_ok(url)


@pytest.mark.parametrize("url", [
    "https://192.168.1.1/x",
    "https://localhost/x",
    "https://api:8000/api/health",
    "https://fcm.googleapis.com.evil.com/x",
    "https://evilpush.apple.com/x",
    "http://fcm.googleapis.com/x",
    "https://fcm.googleapis.com:8443/x",
])
def test_other_hosts_refused(url):
    assert not push_host_ok(url)
