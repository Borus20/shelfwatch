import io
import json
import os
import re
import smtplib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from bs4 import BeautifulSoup
from openpyxl import load_workbook

from shelfwatch import notify as notes
from shelfwatch.compare import compare
from shelfwatch.config import Config, ConfigError, Own, Shop, load
from shelfwatch.demo import Street, World, month, shops
from shelfwatch.extract import Offer, from_list, from_schema, pick
from shelfwatch.fetch import Fetcher, FetchError, Page
from shelfwatch.prices import money, parse_price, similarity
from shelfwatch.report import describe, excel
from shelfwatch.run import run
from shelfwatch.store import Store
from shelfwatch.chart import ticks
from shelfwatch.texts import LANGUAGES, TEXTS
from shelfwatch.web import server

DAY = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Prices(unittest.TestCase):
    def test_parse(self):
        for text, cents in {
            "12,90 €": 1290,
            "€12.90": 1290,
            "1.234,50 €": 123450,
            "$1,299.00": 129900,
            "ab 12,90 EUR*": 1290,
            "1 299 ₽": 129900,
            "1\u00a0299,50 ₽": 129950,
            "15,-": 1500,
            "1.299,–": 129900,
            "1.299": 129900,
            "0.125": 13,
            "0,5": 50,
            "CHF 1'299.90": 129990,
            "7": 700,
            "12,90 € 15,90 €": 1290,
            "12,90 15,90": 1290,
            "2.999": 299900,
            "12.": 1200,
            "1.234.567,89": 123456789,
            "0,999": 100,
            "9,999.5": 999950,
        }.items():
            self.assertEqual(parse_price(text), cents, text)
        for text in ("", None, "Preis auf Anfrage", "€"):
            self.assertIsNone(parse_price(text))

    def test_parse_other_scripts(self):
        for text, cents in {
            "¥1,299（税込）": 129900,
            "1,299円": 129900,
            "₹1,29,999.00": 12999900,
            "₩12,900": 1290000,
            "₺1.299,90": 129990,
            "R$ 1.299,90": 129990,
            "Rp 125.000": 12500000,
            "١٬٢٩٩٫٥٠ ر.س": 129950,
            "１，２９９円": 129900,
        }.items():
            self.assertEqual(parse_price(text), cents, text)

    def test_money(self):
        self.assertEqual(
            {x: money(123456750, x).replace("\u00a0", " ").replace("\u202f", " ") for x in LANGUAGES},
            {
                "en": "€1,234,567.50",
                "es": "1.234.567,50 €",
                "pt": "€ 1.234.567,50",
                "fr": "1 234 567,50 €",
                "de": "1.234.567,50 €",
                "it": "1.234.567,50 €",
                "ru": "1 234 567,50 €",
                "tr": "€1.234.567,50",
                "zh": "€1,234,567.50",
                "ja": "€1,234,567.50",
                "ko": "€1,234,567.50",
                "hi": "€12,34,567.50",
                "id": "€ 1.234.567,50",
                "ar": "1,234,567.50 €",
            },
        )
        self.assertEqual(money(-5, "de"), "−0,05\u00a0€")
        self.assertEqual(money(129900, "ja", "JPY"), "¥1,299")
        self.assertEqual(money(1250, "en", "CHF"), "CHF\u00a012.50")

    def test_similar_names(self):
        self.assertEqual(similarity("Kenya Nyeri, 0,25 kg", "Nyeri Kenya 250g"), 1)
        self.assertEqual(similarity("Kenya Nyeri 250 g", "Kenya Nyeri 1 kg"), 0)
        self.assertLess(similarity("Kenya Nyeri 250 g", "Colombia Huila 250 g"), 0.1)
        self.assertEqual(similarity("Café Crème 1l", "cafe creme 1000 ml"), 1)
        self.assertEqual(similarity("Kenya Nyeri 12 oz", "Kenya Nyeri 340 g"), 1)
        self.assertEqual(similarity("ケニア コーヒー豆 250グラム", "コーヒー豆 ケニア 250g"), 1)
        self.assertGreater(similarity("肯尼亚咖啡豆250克", "肯尼亚咖啡豆 250g 袋装"), 0.72)
        self.assertEqual(similarity("肯尼亚咖啡豆250克", "肯尼亚咖啡豆500克"), 0)


class Pages(unittest.TestCase):
    def test_pick(self):
        n = BeautifulSoup('<div data-x="7"><a href="/p">Name <b>x</b></a><i class="old"></i></div>', "lxml").div
        self.assertEqual(
            [pick(n, s) for s in ("a", "a@href", "@data-x", ".old || a b", ".nothing")], ["Name x", "/p", "7", "x", ""]
        )

    def test_list_and_dangerous_links(self):
        html = """
            <li><a href="javascript:alert(1)">A</a><u>5 €</u></li>
            <li><a href="/b#top">B</a><u>nope</u><s>Sold out</s></li>
            <li><u>3</u></li>"""
        got = list(
            from_list(
                Page("https://shop.test/list", html),
                BeautifulSoup(html, "lxml"),
                Shop("s", [], item="li", fields={"name": "a", "price": "u", "url": "a@href", "stock": "s"}),
            )
        )
        self.assertEqual(
            [(o.name, o.cents, o.url, o.in_stock) for o in got],
            [("A", 500, "", True), ("B", None, "https://shop.test/b#top", False)],
        )

    def test_schema(self):
        def read(data):
            return from_schema(
                Page("https://s.test/p", ""),
                BeautifulSoup(
                    '<script type="application/ld+json">broken</script>'
                    f'<script type="application/ld+json">{json.dumps(data)}</script>',
                    "lxml",
                ),
            )

        o = read(
            {
                "@graph": [
                    {"@type": "BreadcrumbList"},
                    {
                        "@type": ["Product", "Thing"],
                        "name": "X",
                        "gtin13": "123",
                        "offers": [{"price": "9.5"}, {"price": 7, "availability": "http://schema.org/OutOfStock"}],
                    },
                ]
            }
        )
        self.assertEqual((o.name, o.cents, o.ean, o.in_stock), ("X", 700, "123", False))
        self.assertEqual(
            read({"@type": "Product", "name": "Y", "offers": {"@type": "AggregateOffer", "lowPrice": "1.299"}}).cents,
            130,
        )
        self.assertIsNone(read({"@type": "Article", "name": "Z"}))


class Local(BaseHTTPRequestHandler):
    """A server whose answers a test prescribes."""

    answers: dict = {}
    asked: list = []

    def do_GET(self):
        self.asked.append(self.path)
        got = self.answers.get(self.path, (404, "", {}))
        status, text, head = got.pop(0) if isinstance(got, list) else got
        self.send_response(status)
        for k, v in head.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(text.encode())

    def do_POST(self):
        self.asked.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.send_response(self.answers.get("POST", 200))
        self.end_headers()

    def log_message(self, *a):
        pass


class WithServer(unittest.TestCase):
    def setUp(self):
        Local.answers, Local.asked = {}, []
        self.http = HTTPServer(("127.0.0.1", 0), Local)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.slept = []

    def fetcher(self, **kw):
        return Fetcher(kw.pop("delay", 0), sleep=self.slept.append, **kw)


class Fetching(WithServer):
    def test_robots(self):
        Local.answers = {
            "/robots.txt": (200, "User-agent: *\nDisallow: /private\nCrawl-delay: 4", {}),
            "/a": (200, "ä", {}),
        }
        f = self.fetcher()
        self.assertEqual(f.get(self.url + "/a").text, "ä")
        self.assertEqual(f.delay, 4)
        with self.assertRaisesRegex(FetchError, "robots"):
            f.get(self.url + "/private/x")
        self.assertNotIn("/private/x", Local.asked)

    def test_robots_in_trouble_means_hands_off(self):
        Local.answers = {"/robots.txt": (500, "", {}), "/a": (200, "x", {})}
        with self.assertRaisesRegex(FetchError, "robots"):
            self.fetcher().get(self.url + "/a")

    def test_tries_again_and_gives_up(self):
        Local.answers = {
            "/a": [(503, "", {}), (429, "", {"Retry-After": "7"}), (200, "ok", {})],
            "/b": (404, "", {}),
            "/c": (500, "", {}),
        }
        self.assertEqual(self.fetcher().get(self.url + "/a").text, "ok")
        self.assertEqual(self.slept, [2, 7])
        for path, times in (("/b", 1), ("/c", 3)):
            with self.assertRaises(FetchError):
                self.fetcher().get(self.url + path)
            self.assertEqual(Local.asked.count(path), times)

    def test_pause_between_requests(self):
        Local.answers = {"/a": (200, "x", {})}
        self.fetcher(delay=5).get(self.url + "/a")
        self.assertEqual(len(self.slept), 1)  # between robots.txt and the page
        self.assertGreater(self.slept[0], 4)

    def test_nobody_there(self):
        with self.assertRaises(FetchError):
            self.fetcher().get("http://127.0.0.1:9/")


class History(unittest.TestCase):
    def setUp(self):
        self.s, self.n = Store(":memory:"), 0
        self.addCleanup(self.s.close)

    def look(self, *offers, **kw):
        self.n += 1
        return self.s.record(
            "Shop", [Offer(k, k, c, in_stock=ok) for k, c, ok in offers], DAY + timedelta(days=self.n), **kw
        )

    def kinds(self):
        got = [(e["kind"], e["name"], e["old"], e["new"]) for e in reversed(self.s.events(unsent=True))]
        self.s.db.execute("UPDATE event SET sent = 1")
        return got

    BASE = (("a", 100, True), ("b", 200, True), ("c", 300, True), ("d", 400, True))

    def test_first_look_is_silent(self):
        self.look(*self.BASE)
        self.assertEqual(self.kinds(), [])

    def test_changes(self):
        self.look(*self.BASE)
        self.look(("a", 110, True), ("b", 200, False), *self.BASE[2:], ("e", 5, True))
        self.assertEqual(
            self.kinds(), [("price", "a", 100, 110), ("out_of_stock", "b", None, 200), ("new", "e", None, 5)]
        )
        self.look(("a", 110, True), ("b", 200, True), *self.BASE[2:], ("e", 5, True))
        self.assertEqual(self.kinds(), [("in_stock", "b", None, 200)])

    def test_gone_only_after_two_looks_and_back(self):
        self.look(*self.BASE)
        self.look(*self.BASE[1:])
        self.assertEqual(self.kinds(), [])
        self.look(*self.BASE[1:])
        self.assertEqual(self.kinds(), [("gone", "a", 100, None)])
        self.look(*self.BASE[1:])
        self.look(*self.BASE)
        self.assertEqual(self.kinds(), [("back", "a", None, 100)])

    def test_a_slipped_decimal_point_is_not_believed(self):
        self.look(*self.BASE)
        self.look(("a", 1, True), *self.BASE[1:])
        self.look(*self.BASE)
        self.assertEqual(self.kinds(), [])
        self.look(("a", 1, True), *self.BASE[1:])
        self.look(("a", 1, True), *self.BASE[1:])  # seen twice: it is true
        self.assertEqual(self.kinds(), [("price", "a", 100, 1)])

    def test_a_redesign_is_not_a_clearance(self):
        self.look(*self.BASE)
        for _ in range(3):
            self.assertEqual(self.look().state, "failed")
        self.assertEqual(self.look(*((k, None, True) for k, _, _ in self.BASE)).state, "failed")
        self.assertEqual([k[0] for k in self.kinds()], ["trouble"])  # said once
        self.look(*self.BASE)
        self.assertEqual([k[0] for k in self.kinds()], ["recovered"])
        self.assertTrue(all(p["cents"] and not p["gone"] for p in self.s.products()))

    def test_unread_price_and_partly_read_shop(self):
        self.look(*self.BASE)
        self.look(("a", None, True), *self.BASE[1:3], problems=["d is broken"])
        self.look(("a", None, True), *self.BASE[1:3], problems=["d is broken"])
        self.assertEqual(self.kinds(), [])


class Comparing(unittest.TestCase):
    def test_rows(self):
        s = Store(":memory:")
        self.addCleanup(s.close)
        s.record(
            "One",
            [
                Offer("1", "Kenya Nyeri 250 g", 900, ean="111"),
                Offer("2", "House Espresso 1 kg", 2000),
                Offer("3", "Lonely Tea", 5),
            ],
            DAY,
        )
        s.record(
            "Two",
            [
                Offer("1", "Something quite different", 800, ean="111", in_stock=False),
                Offer("2", "Espresso House, 1000g", 2100),
                Offer("3", "House Espresso 250 g", 700),
            ],
            DAY,
        )
        rows = compare(s, Config([], own=[Own("k", "Kenya", 1000, "111"), Own("e", "House Espresso 1 kg", 1900)]))
        self.assertEqual(
            [(r.name, sorted(p["cents"] for p in r.offers.values()), r.low) for r in rows],
            [
                ("Kenya", [800, 900], 900),
                ("House Espresso 1 kg", [2000, 2100], 2000),
                ("Lonely Tea", [5], 5),
                ("House Espresso 250 g", [700], 700),
            ],
        )
        self.assertAlmostEqual(rows[0].above, 11.11, 2)
        self.assertEqual(rows[1].above, -5)

    def test_ticks(self):
        for low, high in ((7.2, 13.4), (0, 0.3), (980, 1020), (5, 5)):
            t = ticks(low, high)
            self.assertTrue(t[0] <= low and t[-1] >= high and 2 <= len(t) <= 7, (low, high, t))


class Notifying(WithServer):
    def setUp(self):
        super().setUp()
        self.s = Store(":memory:")
        self.addCleanup(self.s.close)
        for n, c in enumerate((1000, 1100, 1105)):
            self.s.record("Shop", [Offer("a", "Tea", c), *[Offer(k, k, 1) for k in "bcd"]], DAY + timedelta(days=n))

    def test_telegram(self):
        cfg = Config([], telegram_chat="42", alert_percent=1)
        with mock.patch.dict(os.environ, {"SHELFWATCH_TELEGRAM_TOKEN": "T", "SHELFWATCH_TELEGRAM_API": self.url}):
            Local.answers = {"POST": 500}
            with self.assertLogs("shelfwatch.notify", "ERROR") as log:
                self.assertEqual(notes.notify(self.s, cfg), 0)
            self.assertNotIn("botT", "".join(log.output))
            Local.answers = {}
            self.assertEqual(notes.notify(self.s, cfg), 1)  # the 0.5% change is too small to tell
            self.assertEqual(notes.notify(self.s, cfg), 0)  # and nothing is said twice
        path, body = Local.asked[-1]
        self.assertEqual((path, body["chat_id"]), ("/botT/sendMessage", "42"))
        self.assertIn("Tea, €10.00 → €11.00 (+10%)", body["text"])

    def test_missing_token_keeps_the_message(self):
        with mock.patch.dict(os.environ, clear=True), self.assertLogs("shelfwatch.notify", "ERROR"):
            self.assertEqual(notes.notify(self.s, Config([], telegram_chat="42")), 0)
        self.assertEqual(len(self.s.events(unsent=True)), 2)

    def test_webhook_and_mail(self):
        self.assertEqual(notes.notify(self.s, Config([], webhook=self.url + "/hook")), 1)
        self.assertEqual(Local.asked[-1][1]["events"][0]["new"], 1100)
        with (
            mock.patch.object(smtplib, "SMTP_SSL") as smtp,
            mock.patch.dict(
                os.environ,
                {"SHELFWATCH_SMTP": "mail.test:465", "SHELFWATCH_SMTP_USER": "u", "SHELFWATCH_SMTP_PASSWORD": "p"},
            ),
        ):
            notes.email("1 change\n\nx", ["a@b.test"])
            server_ = smtp.return_value.__enter__.return_value
            server_.login.assert_called_once_with("u", "p")
            self.assertEqual(server_.send_message.call_args[0][0]["Subject"], "Shelfwatch: 1 change")


class Settings(unittest.TestCase):
    def load(self, text, csv=None):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "c.toml").write_text(text, encoding="utf-8")
            if csv is not None:
                Path(d, "p.csv").write_text(csv, encoding="utf-8")
            return load(Path(d, "c.toml"))

    def test_example_is_valid(self):
        cfg = load(Path(__file__).parent.parent / "shelfwatch/examples/shelfwatch.toml")
        self.assertEqual((len(cfg.shops), cfg.every, cfg.own[0].cents), (2, 21600, 1390))

    def test_mistakes_are_explained(self):
        shop = '[[shop]]\nname="a"\nstart="https://a.test"\n'
        for text, words in (
            (shop + "itm='x'", "unknown setting 'itm'"),
            (shop + "item='x'", "fields.name"),
            ("[watch]\nevery='soon'\n" + shop, "30m"),
            ("", "no \\[\\[shop"),
            ('[[shop]]\nname="a"\nstart="ftp://a"', "not a web address"),
            (shop + shop, "same name"),
            ("x", "c.toml"),
        ):
            with self.assertRaisesRegex(ConfigError, words):
                self.load(text)
        with self.assertRaisesRegex(ConfigError, "line 3"):
            self.load(shop + "[own]\nfile='p.csv'", "name;price\nTea;5,90\nMilk;free\n")
        self.assertEqual(self.load(shop + "[own]\nfile='p.csv'", "\ufeffname;price\nTea;5,90\n").own[0].cents, 590)


class Everything(unittest.TestCase):
    """The demo month: real HTTP, thirty days, a 503, a slipped price and a shop that closes for a redesign."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.cfg = month(Path(cls.dir.name))
        cls.http = server(cls.cfg, port=0)
        threading.Thread(target=cls.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.http.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.dir.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.url + path) as r:
            return r.read(), r.headers

    def test_history_agrees_with_what_the_shops_showed(self):
        world, s = World(), Store(self.cfg.database)
        self.addCleanup(s.close)
        world.day = 29
        now = {(p["shop"], p["name"]): (p["cents"], bool(p["in_stock"])) for p in s.products() if not p["gone"]}
        want = {(1, f"{n} {g} g"): (c, ok) for _, n, g, c, ok in world.goods("nordic")} | {
            (3, f"{n} {g}g"): (c, ok) for _, n, g, c, ok in world.goods("centro")
        }
        self.assertEqual({k: v for k, v in now.items() if k[0] != 2}, want)
        kinds = [e["kind"] for e in s.events(10_000)]
        self.assertEqual((kinds.count("trouble"), kinds.count("recovered")), (1, 1))
        self.assertTrue(all(h["cents"] is None or h["cents"] >= 300 for h in s.db.execute("SELECT cents FROM price")))
        self.assertTrue(all(r["state"] == "ok" for r in s.db.execute("SELECT state FROM run WHERE shop = 1")))

    def test_pages(self):
        home, head = self.get("/")
        self.assertIn(b"Kenya Nyeri", home)
        self.assertIn("default-src 'none'", head["Content-Security-Policy"])
        self.assertIn(b"<svg", self.get("/product?id=C-01")[0] + self.get("/product?id=1")[0])
        self.assertIn(b"Caff\xc3\xa8 Centro", self.get("/changes")[0])
        self.assertEqual(json.loads(self.get("/health")[0]), {"ok": True, "failed": []})
        for path in ("/nothing", "/product?id=999999"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.get(path)
            self.assertEqual(e.exception.code, 404)

    def test_excel(self):
        book = load_workbook(io.BytesIO(self.get("/shelfwatch.xlsx")[0]))
        self.assertEqual(book.sheetnames, ["Comparison", "Changes", "Price history"])
        rows = list(book["Comparison"].values)
        self.assertEqual(rows[0], ("Product", "My price", "Nordic Roast", "Bohnenhaus", "Caffè Centro", "My place"))
        self.assertEqual(len(rows), 25)

    def test_languages(self):
        holes = {k: re.findall(r"\{\w+\}", v) for k, v in TEXTS["en"].items()}
        for language, texts in TEXTS.items():
            with self.subTest(language):
                self.assertEqual({k: re.findall(r"\{\w+\}", v) for k, v in texts.items()}, holes)
                self.assertTrue(all(texts.values()))

                cfg = replace(self.cfg, language=language)
                s = Store(cfg.database)
                self.assertTrue(all(describe(e, cfg) for e in s.events()))
                book = io.BytesIO()
                excel(s, cfg, book)
                s.close()
                sheet = load_workbook(book)[texts["compare"]]
                self.assertEqual(bool(sheet.sheet_view.rightToLeft), language == "ar")

    def test_language_chosen_on_the_page(self):
        for cookie, language in (("ar", "ar"), ("ja", "ja"), ("xx", "en"), ('"><script>', "en")):
            address = f"http://127.0.0.1:{self.http.server_port}/"
            request = urllib.request.Request(address, headers={"Cookie": f"shelfwatch_language={cookie}"})
            with urllib.request.urlopen(request) as r:
                page = r.read().decode()
            self.assertIn(f'<html lang="{language}"', page)
            self.assertIn(TEXTS[language]["title"], page)

    def test_strange_shop_does_not_stop_the_others(self):
        with Street(World()) as street, tempfile.TemporaryDirectory() as d:
            cfg = Config(
                [
                    Shop("bad", ["http://127.0.0.1:9/"]),
                    Shop("odd", [street.url + "/nordic"], item="[[["),
                    *shops(street.url),
                ],
                database=Path(d) / "x.db",
            )
            s = Store(cfg.database)
            with self.assertLogs("shelfwatch.run", "ERROR"):
                got = run(s, cfg, DAY, lambda: Fetcher(0, sleep=lambda x: None))
            s.close()
        self.assertEqual([r.state for r in got], ["failed", "failed", "ok", "ok", "ok"])


class Escaping(unittest.TestCase):
    def test_names_from_the_web_are_only_text(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Config([], database=Path(d) / "x.db")
            s = Store(cfg.database)
            s.record(
                "<b>Shop</b>",
                [Offer("a", "</script><script>alert(1)</script>", 100), Offer("b", '=HYPERLINK("http://x")', 100)],
                DAY,
            )
            out = io.BytesIO()
            excel(s, cfg, out)
            s.close()
            self.assertTrue(any(str(c).startswith("'=") for r in load_workbook(out)["Comparison"].values for c in r))
            http = server(cfg, port=0)
            threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
            for path in ("/", "/product?id=1"):
                with urllib.request.urlopen(f"http://127.0.0.1:{http.server_port}{path}") as r:
                    page = r.read()
                self.assertNotIn(b"<script>alert", page)
                self.assertNotIn(b"<b>Shop", page)
            http.shutdown()
            http.server_close()


if __name__ == "__main__":
    unittest.main()
