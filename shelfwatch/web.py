"""A read-only page over the history: the comparison, every product's chart, the changes, the Excel file."""

import io
import json
import logging
import secrets
from dataclasses import replace
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from jinja2 import Environment, PackageLoader, select_autoescape
from markupsafe import Markup

from .chart import chart
from .compare import compare
from .config import Config
from .prices import WHOLE_ONLY, grouped, money
from .report import describe, excel
from .store import Store
from .texts import LANGUAGES, RIGHT_TO_LEFT, TEXTS

log = logging.getLogger(__name__)
HTML = "text/html; charset=utf-8"
PLAIN = "text/plain; charset=utf-8"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def share_above(rows: list) -> dict:
    """How my prices stand against the lowest ones."""
    placed = [r.above for r in rows if r.above is not None]
    dearer = [a for a in placed if a > 0]
    return {
        "all": len(placed),
        "best": len(placed) - len(dearer),
        "above": len(dearer),
        "avg": sum(dearer) / max(1, len(dearer)),
    }


class Site:
    """The pages in one language."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.env = Environment(
            loader=PackageLoader("shelfwatch"), autoescape=select_autoescape(), trim_blocks=True, lstrip_blocks=True
        )
        self.env.globals.update(
            t=TEXTS[cfg.language],
            lang=cfg.language,
            languages=LANGUAGES,
            rtl=cfg.language in RIGHT_TO_LEFT,
            describe=lambda e: describe(e, cfg),
            tag=self._tag,
        )

    def _tag(self, cents: int, kind: str = "") -> Markup:
        """A price the way a shelf label shows it: large whole part, small cents."""
        language, currency = self.cfg.language, self.cfg.currency
        if currency in WHOLE_ONLY:
            whole, rest = grouped(round(cents / 100), language), ""
        else:
            whole, rest = grouped(cents // 100, language), f"{cents % 100:02}"
        label = Markup('<span class="tag {}" dir="ltr" title="{}"><b>{}</b><sup>{}</sup></span>')
        return label.format(kind, money(cents, language, currency), whole, rest)

    def render(self, path: str, query: dict[str, list[str]], nonce: str) -> tuple[int, str, bytes]:
        store = Store(self.cfg.database)
        try:
            shops = store.shops()
            names = {s["id"]: s["name"] for s in shops}
            if path == "/health":
                bad = [s["name"] for s in shops if s["state"] == "failed"]
                answer = json.dumps({"ok": not bad, "failed": bad})
                return (503 if bad else 200), "application/json", answer.encode()
            if path == "/shelfwatch.xlsx":
                out = io.BytesIO()
                excel(store, self.cfg, out)
                return 200, XLSX, out.getvalue()

            common = {
                "nonce": nonce,
                "shops": shops,
                "names": names,
                # kept in one piece inside right-to-left text
                "updated": "\u2068" + max((s["at"] or "" for s in shops), default="").replace("T", " ")[:16] + "\u2069",
            }
            if path == "/changes":
                return self._html("changes", events=store.events(500), **common)
            if path == "/":
                rows = compare(store, self.cfg)
                return self._html("compare", rows=rows, mine=share_above(rows), events=store.events(12), **common)
            if path == "/product":
                found = self._product(store, (query.get("id") or [""])[0], names)
                if found:
                    return self._html("product", **found, **common)
            return 404, PLAIN, b"404"
        finally:
            store.close()

    def _product(self, store: Store, wanted: str, names: dict[int, str]) -> dict | None:
        """Looks a row up by my own article number or by the number of any offer in it."""
        for row in compare(store, self.cfg):
            ids = {p["id"] for p in row.offers.values()}
            if (row.own and row.own.sku == wanted) or wanted in map(str, ids):
                events = [e for e in store.events(100_000) if e["product"] in ids]
                return {"row": row, "chart": chart(row, store, self.cfg, names), "events": events[:60]}
        return None

    def _html(self, page: str, **data) -> tuple[int, str, bytes]:
        return 200, HTML, self.env.get_template(f"{page}.html").render(page=page, **data).encode()


def server(cfg: Config, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    sites = {language: Site(replace(cfg, language=language)) for language in LANGUAGES}

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "shelfwatch", ""

        def _language(self) -> str:
            """The one chosen on the page, or the one from the config file."""
            try:
                chosen = SimpleCookie(self.headers.get("Cookie", "")).get("shelfwatch_language")
            except CookieError:
                chosen = None
            return chosen.value if chosen and chosen.value in LANGUAGES else cfg.language

        def do_GET(self) -> None:
            url, nonce = urlsplit(self.path), secrets.token_urlsafe(12)
            try:
                status, kind, body = sites[self._language()].render(url.path, parse_qs(url.query), nonce)
            except Exception:
                log.exception("%s", url.path)
                status, kind, body = 500, PLAIN, b"500"
            policy = [
                "default-src 'none'",
                f"style-src 'nonce-{nonce}'",
                f"script-src 'nonce-{nonce}'",
                "base-uri 'none'",
                "form-action 'none'",
                "frame-ancestors 'none'",
            ]
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "; ".join(policy))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            log.debug(fmt, *args)

    return ThreadingHTTPServer((host, port), Handler)
