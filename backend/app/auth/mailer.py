import logging
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

import aiosmtplib

from app.core import integrations

log = logging.getLogger(__name__)


async def send_mail(to: str, subject: str, text: str, cfg: "integrations.Integrations | None" = None, *,
                    html: str | None = None, headers: dict | None = None, reply_to: str | None = None,
                    from_name: str | None = None) -> None:
    cfg = cfg or await integrations.get()
    if not cfg.smtp_host:
        raise RuntimeError("Почта не настроена")
    msg = EmailMessage()
    sender = cfg.smtp_from or cfg.smtp_user
    if from_name:  # своё имя отправителя (менеджер), адрес — тот же ящик компании
        from email.headerregistry import Address
        sender = str(Address(display_name=from_name, addr_spec=parseaddr(sender)[1]))
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    addr = parseaddr(cfg.smtp_from or cfg.smtp_user)[1]
    msg["Message-ID"] = make_msgid(domain=addr.split("@")[-1] if "@" in addr else None)
    if reply_to:
        msg["Reply-To"] = reply_to
    for k, v in (headers or {}).items():
        msg[k] = v
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    await aiosmtplib.send(
        msg,
        hostname=cfg.smtp_host,
        port=cfg.smtp_port,
        username=cfg.smtp_user or None,
        password=cfg.smtp_password or None,
        use_tls=cfg.smtp_ssl,
        start_tls=cfg.smtp_tls and not cfg.smtp_ssl,
        timeout=20,
    )
    log.info("mail sent to %s: %s", to, subject)
