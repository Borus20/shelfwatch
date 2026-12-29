"""Three made-up coffee shops on this computer, a month of days, and the usual accidents of the real web.

The shops are read over HTTP exactly like real ones; only the calendar is made up."""

import json
import random
import threading
from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import Config, Shop, load_own
from .fetch import Fetcher
from .run import run
from .store import Store

GOODS = [  # name, grams, usual price in cents
    ("Kenya Nyeri", 250, 1390),
    ("Ethiopia Yirgacheffe", 250, 1290),
    ("Colombia Huila", 250, 1150),
    ("Brazil Santos", 1000, 2490),
    ("Guatemala Antigua", 250, 1240),
    ("Costa Rica Tarrazu", 250, 1320),
    ("Sumatra Mandheling", 250, 1190),
    ("Rwanda Bourbon", 250, 1350),
    ("Peru Cajamarca", 500, 1890),
    ("Honduras Marcala", 500, 1790),
    ("House Espresso", 1000, 2290),
    ("House Espresso", 250, 790),
    ("Dark Harbour Espresso", 1000, 2590),
    ("Morning Filter Blend", 500, 1450),
    ("Decaf Night Shift", 250, 1090),
    ("Panama Geisha", 100, 2890),
    ("Burundi Kayanza", 250, 1410),
    ("India Monsooned Malabar", 250, 1120),
    ("Mexico Chiapas", 500, 1690),
    ("Uganda Rwenzori", 250, 1080),
    ("Yemen Mocha Haraz", 250, 2690),
    ("Nicaragua Jinotega", 250, 1130),
    ("Papua Sigri", 250, 1260),
    ("El Salvador Pacamara", 250, 1480),
]


def ean(i: int) -> str:
    s = f"40000000{i:04}"
    return s + str(-sum(int(c) * (3 if n % 2 else 1) for n, c in enumerate(s)) % 10)


class World:
    """Prices of every shop on every day, always the same for the same seed."""

    def __init__(self, days: int = 30, seed: int = 11):
        self.day, self.stumbled = 0, False
        self.prices: dict[str, list[list[tuple[int, bool] | None]]] = {}
        for n, (shop, level, nervous) in enumerate(
            (("nordic", 1.03, 0.05), ("bohne", 0.97, 0.09), ("centro", 1.0, 0.035))
        ):
            r = random.Random(seed + n)
            table = []
            for i, (_, _, usual) in enumerate(GOODS):
                if r.random() < 0.18:
                    table.append([None] * days)
                    continue
                base = self._nice(usual * level * r.uniform(0.93, 1.08))
                price, sale, sold_out, row = base, 0, 0, []
                leaves = r.randrange(12, days) if r.random() < 0.06 else days
                comes = r.randrange(6, 24) if r.random() < 0.08 else 0
                for d in range(days):
                    if sale:
                        sale -= 1
                        price = price if sale else base
                    elif r.random() < nervous:
                        if r.random() < 0.55:
                            sale, price = r.randrange(3, 9), self._nice(base * r.uniform(0.78, 0.92))
                        else:
                            base = price = self._nice(base * r.uniform(0.95, 1.09))
                    sold_out = sold_out - 1 if sold_out else r.randrange(2, 7) if r.random() < 0.012 else 0
                    row.append((price, not sold_out) if comes <= d < leaves else None)
                table.append(row)
            self.prices[shop] = table
        if days < 20:
            return
        slip = next(i for i, row in enumerate(self.prices["bohne"]) if row[16] and row[17] and row[18] and row[0])
        # a slipped decimal point, for one day
        cents, _ = self.prices["bohne"][slip][17]
        self.prices["bohne"][slip][17] = (cents // 100, True)

    @staticmethod
    def _nice(cents: float) -> int:
        return max(100, round(cents / 100) * 100 - 10)

    def goods(self, shop: str):
        for i, row in enumerate(self.prices[shop]):
            if row[self.day]:
                yield i, *GOODS[i][:2], *row[self.day]

    def page(self, path: str) -> tuple[int, str]:
        host, _, rest = path.strip("/").partition("/")
        if path == "/robots.txt":
            return 200, "User-agent: *\nDisallow: /nordic/checkout\n"
        if host == "nordic":  # a list in English with pages, barcodes and old prices crossed out
            if self.day == 9 and not self.stumbled:
                self.stumbled = True
                return 503, "Back in a moment"
            goods, n = list(self.goods("nordic")), int(rest or 1)
            cards = "".join(f"""<article class="card" data-ean="{ean(i)}">
                <h3><a href="/nordic/p/{i}">{name} {g} g</a></h3>
                <p class="price">€{c / 100:.2f}</p>
                <p class="stock">{"In stock" if ok else "Sold out"}</p>
                </article>""" for i, name, g, c, ok in goods[(n - 1) * 9 : n * 9])
            return 200, f"<h1>Coffee</h1>{cards}" + (
                f'<a class="next" href="/nordic/{n + 1}">Next</a>' if n * 9 < len(goods) else ""
            )
        if host == "bohne":  # a table in German, no barcodes, names in its own way
            rows = "".join(f"""<tr>
                <td class="n"><a href="?p={i}">{name}, {f"{g / 1000:g}".replace(".", ",")} kg</a></td>
                <td class="pr">{f"{c / 100:.2f}".replace(".", ",")}&nbsp;€*</td>
                <td class="av">{"sofort lieferbar" if ok else "ausverkauft"}</td>
                </tr>""" for i, name, g, c, ok in self.goods("bohne"))
            return 200, f"<table>{rows}</table><small>* inkl. MwSt.</small>"
        if host == "centro":  # only links; the prices are on the product pages, as schema.org data
            if self.day in (22, 23):
                return 200, "<h1>Stiamo arrivando con un sito nuovo!</h1>"
            if not rest:
                return 200, "".join(
                    f'<a class="caffe" href="/centro/{i}">{name}</a>' for i, name, *_ in self.goods("centro")
                )
            for i, name, g, c, ok in self.goods("centro"):
                if str(i) == rest:
                    data = {
                        "@context": "https://schema.org",
                        "@type": "Product",
                        "name": f"{name} {g}g",
                        "gtin13": ean(i),
                        "offers": {
                            "@type": "Offer",
                            "price": f"{c / 100:.2f}",
                            "priceCurrency": "EUR",
                            "availability": "https://schema.org/" + ("InStock" if ok else "OutOfStock"),
                        },
                    }
                    return 200, f'<h1>{escape(name)}</h1><script type="application/ld+json">{json.dumps(data)}</script>'
        return 404, "404"


class Street:
    """The three shops behind one local address."""

    def __init__(self, world: World):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                status, text = world.page(self.path.split("?")[0])
                body = text.encode()
                self.send_response(status)
                self.send_header(
                    "Content-Type", "text/plain" if self.path == "/robots.txt" else "text/html; charset=utf-8"
                )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self) -> "Street":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()


def shops(url: str) -> list[Shop]:
    return [
        Shop(
            "Nordic Roast",
            [f"{url}/nordic"],
            item=".card",
            next="a.next",
            fields={"name": "h3", "price": ".price", "url": "a@href", "ean": "@data-ean", "stock": ".stock"},
        ),
        Shop("Bohnenhaus", [f"{url}/bohne"], item="tr", fields={"name": ".n", "price": ".pr", "stock": ".av"}),
        Shop("Caffè Centro", [f"{url}/centro"], follow="a.caffe"),
    ]


def month(folder: Path, language: str = "en", days: int = 30) -> Config:
    folder.mkdir(exist_ok=True)
    for old in folder.glob("demo.db*"):
        old.unlink()
    r = random.Random(5)
    prices = folder / "my-prices.csv"
    prices.write_text(
        "sku,name,price,ean\n"
        + "".join(
            f"C-{i + 1:02},{name} {g} g,{World._nice(p * r.uniform(0.94, 1.09)) / 100:.2f},{ean(i)}\n"
            for i, (name, g, p) in enumerate(GOODS[:20])
        ),
        encoding="utf-8",
    )
    world = World(days)
    with Street(world) as street:
        cfg = Config(
            shops=shops(street.url), own=load_own(prices), database=folder / "demo.db", language=language, delay=0
        )
        store = Store(cfg.database)
        try:
            today = datetime.now(timezone.utc).replace(hour=6, minute=0, second=0, microsecond=0)
            for world.day in range(days):
                run(store, cfg, today - timedelta(days=days - 1 - world.day), lambda: Fetcher(0, sleep=lambda s: None))
            with store.db:  # the shops close with the demo, so their addresses lead nowhere
                store.db.execute("UPDATE product SET url = ''")
        finally:
            store.close()
    return cfg
