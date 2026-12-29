"""A read-only page over the history: the comparison, every product's chart, the changes, the Excel file."""
from __future__ import annotations

import io
import json
import logging
import math
import secrets
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from jinja2 import Environment, PackageLoader, select_autoescape
from markupsafe import Markup

from .compare import Row, compare
from .config import Config
from .prices import money
from .report import describe, excel
from .store import Store
from .texts import TEXTS

log = logging.getLogger(__name__)
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


def _time(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def ticks(low: float, high: float) -> list[float]:
    """Four to six round numbers that enclose the range."""
    raw = ((high - low) or high or 1) / 4
    unit = 10.0 ** math.floor(math.log10(raw))
    step = next(m * unit for m in (1, 2, 2.5, 5, 10) if m * unit >= raw * 0.999)
    return [round(step * i, 6) for i in range(math.floor(low / step), math.ceil(high / step) + 1)]


def chart(row: Row, store: Store, cfg: Config, names: dict[int, str]) -> dict | None:
    """Coordinates for the template and points for the pointer. A price holds until the next change, so the lines are steps."""
    if len(names) > 8:
        names = dict(list(names.items())[:8])
    history: dict[int, list] = {}
    shop_of = {p["id"]: s for s, p in row.offers.items() if s in names}
    for h in store.history(shop_of):
        history.setdefault(shop_of[h["product"]], []).append(h)
    prices = [h["cents"] for hs in history.values() for h in hs if h["cents"] is not None] + ([row.own.cents] if row.own else [])
    last = store.db.execute("SELECT max(at), min(at) FROM run").fetchone()
    if not history or not prices or not last[0]:
        return None
    t0, t1 = _time(min(hs[0]["at"] for hs in history.values())), _time(last[0])
    if t1 - t0 < timedelta(hours=1):
        t0 = t1 - timedelta(days=1)
    pad = max((max(prices) - min(prices)) * 0.12, max(prices) * 0.03)
    ys = ticks(max(0, min(prices) - pad) / 100, (max(prices) + pad) / 100)
    w, h, left, right, top, bottom = 960, 340, 58, 170, 12, 30
    x = lambda t: round(left + (t - t0) / (t1 - t0) * (w - left - right), 1)
    y = lambda c: round(top + (ys[-1] - c / 100) / (ys[-1] - ys[0]) * (h - top - bottom), 1)
    lines, order = [], list(names)
    for shop, hs in sorted(history.items()):
        path, pen, end = "", False, None
        for p, n in zip(hs, [*hs[1:], None]):
            if p["cents"] is None:
                pen = False
                continue
            path += f"{'V' if pen else f'M{x(_time(p['at']))} '}{y(p['cents'])}H{x(_time(n['at']) if n else t1)}"
            pen, end = True, p["cents"]
        lines.append({"name": names[shop], "color": SERIES[order.index(shop)], "path": path, "y": y(end) if end is not None else None, "last": hs[-1]["cents"],
                      "points": [[int((_time(p["at"]) - t0).total_seconds()), p["cents"], p["in_stock"]] for p in hs]})
    if row.own:
        lines.append({"name": TEXTS[cfg.language]["mine"], "color": "#1d2327", "path": f"M{left} {y(row.own.cents)}H{w - right}", "dash": True, "y": y(row.own.cents), "last": row.own.cents, "points": [[0, row.own.cents, 1]]})
    labels = sorted((s for s in lines if s["y"] is not None and s["last"] is not None), key=lambda s: s["y"])
    for i, s in enumerate(labels):
        s["label"] = max(s["y"], labels[i - 1]["label"] + 17) if i else s["y"]
    over = labels[-1]["label"] - (h - bottom) if labels else 0
    for s in reversed(labels):  # pushed below the plot: move the pile up again
        if over > 0:
            s["label"] -= over
    days = (t1 - t0) / 5
    return {"w": w, "h": h, "left": left, "right": w - right, "top": top, "bottom": h - bottom, "lines": lines, "ys": [(y(v * 100), money(round(v * 100), cfg.language, cfg.currency)) for v in ys],
            "xs": [(x(t0 + days * i), (t0 + days * i).strftime("%d.%m." if cfg.language != "en" else "%d %b")) for i in range(6)],
            "data": Markup(json.dumps({"t0": int(t0.timestamp()), "span": (t1 - t0).total_seconds(), "left": left, "right": w - right, "w": w, "lines": [{"n": s["name"], "c": s["color"], "p": s["points"]} for s in lines]}).replace("<", "\\u003c"))}


class Site:
    def __init__(self, cfg: Config):
        self.cfg, self.t = cfg, TEXTS[cfg.language]
        env = Environment(loader=PackageLoader("shelfwatch"), autoescape=select_autoescape(), trim_blocks=True, lstrip_blocks=True)
        env.globals.update(t=self.t, lang=cfg.language, money=lambda c: money(c, cfg.language, cfg.currency), describe=lambda e: describe(e, cfg), tag=self._tag)
        self.page = env.get_template("page.html")

    def _tag(self, cents: int, kind: str = "") -> Markup:
        """A price the way a shelf label shows it: large whole part, small cents."""
        whole = f"{cents // 100:,}".replace(",", {"en": ",", "de": "."}.get(self.cfg.language, "\u202f"))
        return Markup('<span class="tag {}" title="{}"><b>{}</b><sup>{:02}</sup></span>').format(kind, money(cents, self.cfg.language, self.cfg.currency), whole, cents % 100)

    def render(self, path: str, query: dict[str, list[str]], nonce: str) -> tuple[int, str, bytes]:
        store = Store(self.cfg.database)
        try:
            shops = store.shops()
            names = {s["id"]: s["name"] for s in shops}
            if path == "/health":
                bad = [s["name"] for s in shops if s["state"] == "failed"]
                return (503 if bad else 200), "application/json", json.dumps({"ok": not bad, "failed": bad}).encode()
            if path == "/shelfwatch.xlsx":
                out = io.BytesIO()
                excel(store, self.cfg, out)
                return 200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", out.getvalue()
            base = {"shops": shops, "names": names, "nonce": nonce, "updated": max((s["at"] or "" for s in shops), default="").replace("T", " ")[:16]}
            if path == "/changes":
                return self._html(view="changes", events=store.events(500), **base)
            rows = compare(store, self.cfg)
            if path == "/product":
                want = (query.get("id") or [""])[0]
                row = next((r for r in rows if r.own and r.own.sku == want or any(str(p["id"]) == want for p in r.offers.values())), None)
                if row:
                    ids = {p["id"] for p in row.offers.values()}
                    return self._html(view="product", row=row, chart=chart(row, store, self.cfg, names), events=[e for e in store.events(100_000) if e["product"] in ids][:60], **base)
            elif path == "/":
                placed = [r.above for r in rows if r.above is not None]
                mine = {"all": len(placed), "best": sum(a <= 0 for a in placed), "above": sum(a > 0 for a in placed), "avg": sum(a for a in placed if a > 0) / max(1, sum(a > 0 for a in placed))}
                return self._html(view="compare", rows=rows, mine=mine, events=store.events(12), **base)
            return 404, "text/plain; charset=utf-8", b"404"
        finally:
            store.close()

    def _html(self, **data) -> tuple[int, str, bytes]:
        return 200, "text/html; charset=utf-8", self.page.render(**data).encode()


def server(cfg: Config, host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    site = Site(cfg)

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "shelfwatch", ""

        def do_GET(self) -> None:
            u, nonce = urlsplit(self.path), secrets.token_urlsafe(12)
            try:
                status, kind, body = site.render(u.path, parse_qs(u.query), nonce)
            except Exception:
                log.exception("%s", u.path)
                status, kind, body = 500, "text/plain; charset=utf-8", b"500"
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            log.debug(fmt, *args)

    return ThreadingHTTPServer((host, port), Handler)
