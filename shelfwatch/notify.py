"""Messages to Telegram, e-mail and your own systems. Secrets come from the environment, never from the config file."""

import json
import logging
import os
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage

from .config import Config
from .report import describe, worth_telling
from .store import Store
from .texts import TEXTS

log = logging.getLogger(__name__)


def digest(events: list, cfg: Config, limit: int = 40) -> str:
    t = TEXTS[cfg.language]
    lines = [describe(e, cfg) for e in events[:limit]]
    if len(events) > limit:
        lines.append(t["more"].format(n=len(events) - limit))
    return t["digest"].format(n=len(events)) + "\n\n" + "\n".join(lines)


def _post(url: str, data: dict) -> None:
    req = urllib.request.Request(
        url, json.dumps(data).encode(), {"Content-Type": "application/json", "User-Agent": "shelfwatch/1.0"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read(65536)


def telegram(text: str, chat: str) -> None:
    token = os.environ["SHELFWATCH_TELEGRAM_TOKEN"]
    base = os.environ.get("SHELFWATCH_TELEGRAM_API", "https://api.telegram.org")
    while text:  # a message holds 4096 characters; cut at a line end
        cut = len(text) if len(text) <= 4000 else (text.rfind("\n", 0, 4000) + 1 or 4000)
        part, text = text[:cut], text[cut:]
        _post(f"{base}/bot{token}/sendMessage", {"chat_id": chat, "text": part, "disable_web_page_preview": True})


def email(text: str, to: list[str]) -> None:
    host, _, port = os.environ["SHELFWATCH_SMTP"].partition(":")
    user, password = os.environ.get("SHELFWATCH_SMTP_USER", ""), os.environ.get("SHELFWATCH_SMTP_PASSWORD", "")
    m = EmailMessage()
    m["Subject"], m["To"], m["From"] = (
        "Shelfwatch: " + text.split("\n", 1)[0],
        ", ".join(to),
        os.environ.get("SHELFWATCH_SMTP_FROM", user),
    )
    m.set_content(text)
    if port == "465":
        server = smtplib.SMTP_SSL(host, 465, timeout=20, context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(host, int(port or 587), timeout=20)
    with server as s:
        if port != "465" and (user or s.has_extn("starttls") or s.ehlo()[0] and s.has_extn("starttls")):
            s.starttls(context=ssl.create_default_context())
        if user:
            s.login(user, password)
        s.send_message(m)


def notify(store: Store, cfg: Config) -> int:
    """Sends what has not been sent yet. If every channel fails, the changes wait for the next time."""
    fresh = store.events(10_000, unsent=True)
    if not fresh:
        return 0
    events = [e for e in fresh if worth_telling(e, cfg)]
    channels = []
    if cfg.telegram_chat:
        channels.append(("Telegram", lambda text: telegram(text, cfg.telegram_chat)))
    if cfg.email_to:
        channels.append(("e-mail", lambda text: email(text, cfg.email_to)))
    if cfg.webhook:
        channels.append(
            (
                "webhook",
                lambda text: _post(
                    cfg.webhook,
                    {
                        "text": text,
                        "events": [
                            {k: e[k] for k in ("at", "shop_name", "name", "url", "kind", "old", "new", "note")}
                            for e in events
                        ],
                    },
                ),
            )
        )
    delivered = not channels
    if events:
        text = digest(events, cfg)
        for name, send in channels:
            try:
                send(text)
                delivered = True
            except KeyError as e:
                log.error("%s: the environment variable %s is not set", name, e.args[0])
            except (OSError, smtplib.SMTPException, ValueError) as e:
                # the address may contain the token: the log gets only the kind of the error
                log.error(
                    "%s: not sent (%s%s)",
                    name,
                    type(e).__name__,
                    f" {e.code}" if isinstance(e, urllib.error.HTTPError) else "",
                )
    if delivered or not events:
        store.mark_sent(fresh[0]["id"])
    return len(events) if delivered else 0
