"""Reading shelfwatch.toml. Every mistake is reported in words, with its place in the file."""

import csv
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .prices import parse_price
from .texts import LANGUAGES

# how shops say that something is not there; a shop can bring its own words with `out_of_stock`
SOLD_OUT = (
    "out of stock",
    "sold out",
    "unavailable",
    "agotado",
    "esgotado",
    "épuisé",
    "rupture de stock",
    "ausverkauft",
    "nicht verfügbar",
    "esaurito",
    "non disponibile",
    "нет в наличии",
    "распродан",
    "tükendi",
    "stokta yok",
    "缺货",
    "售罄",
    "売り切れ",
    "在庫切れ",
    "품절",
    "स्टॉक में नहीं",
    "habis",
    "stok kosong",
    "نفد",
    "غير متوفر",
)

FIELDS = {"name", "price", "url", "ean", "stock"}


class ConfigError(Exception):
    pass


@dataclass
class Shop:
    name: str
    start: list[str]
    item: str = ""  # a list page: one product per match of this selector
    fields: dict[str, str] = field(default_factory=dict)
    follow: str = ""  # or: links to product pages, read from their schema.org data
    next: str = ""  # link to the next page of the list
    max_pages: int = 50
    out_of_stock: list[str] = field(default_factory=lambda: list(SOLD_OUT))


@dataclass
class Own:
    sku: str
    name: str
    cents: int
    ean: str = ""


@dataclass
class Config:
    shops: list[Shop]
    own: list[Own] = field(default_factory=list)
    database: Path = Path("shelfwatch.db")
    language: str = "en"
    currency: str = "EUR"
    every: int = 6 * 3600  # seconds between runs of `watch`
    delay: float = 1.5  # seconds between two requests to the same shop
    alert_percent: float = 1.0
    telegram_chat: str = ""
    email_to: list[str] = field(default_factory=list)
    webhook: str = ""


def duration(text: str) -> int:
    m = re.fullmatch(r"\s*(\d+)\s*([smhd])\s*", str(text))
    if not m or not int(m[1]):
        raise ConfigError(f"every = {text!r}: write a number and a unit, such as 30m, 6h or 1d")
    return int(m[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]]


def _known(table: dict, allowed: set[str], where: str) -> None:
    for key in table:
        if key not in allowed:
            raise ConfigError(f"{where}: unknown setting {key!r}. Known ones: {', '.join(sorted(allowed))}")


def load_own(path: Path) -> list[Own]:
    """Your own price list: a CSV with the columns sku, name, price and, if you have it, ean."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise ConfigError(f"your price list {path}: {e.strerror}") from e
    head = text.split("\n", 1)[0]
    rows = csv.DictReader(text.splitlines(), delimiter=max(";,\t", key=head.count))
    names = {(n or "").strip().lower(): n for n in rows.fieldnames or []}
    if not {"name", "price"} <= names.keys():
        raise ConfigError(f"{path}: the first line must hold the column names, among them name and price")
    out = []
    for line, row in enumerate(rows, 2):
        get = lambda k: (row.get(names.get(k, "")) or "").strip()
        price = parse_price(get("price"))
        if price is None:
            raise ConfigError(f"{path}, line {line}: cannot read the price {get('price')!r}")
        out.append(Own(get("sku") or get("ean") or get("name"), get("name"), price, re.sub(r"\D", "", get("ean"))))
    return out


def load(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError(f"{path}: {e.strerror}. `shelfwatch init` writes an example.") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e
    _known(raw, {"watch", "own", "notify", "shop"}, str(path))
    w, n = raw.get("watch", {}), raw.get("notify", {})
    _known(w, {"database", "language", "currency", "every", "delay", "alert_percent"}, "[watch]")
    _known(n, {"telegram_chat", "email_to", "webhook"}, "[notify]")
    shops = []
    for i, s in enumerate(raw.get("shop", []), 1):
        where = f"[[shop]] number {i} ({s.get('name', 'no name')})"
        _known(s, {"name", "start", "item", "fields", "follow", "next", "max_pages", "out_of_stock"}, where)
        start = [s["start"]] if isinstance(s.get("start"), str) else s.get("start", [])
        if not s.get("name") or not start:
            raise ConfigError(f"{where}: name and start are needed")
        for url in start:
            if urlsplit(url).scheme not in ("http", "https"):
                raise ConfigError(f"{where}: {url!r} is not a web address")
        _known(s.get("fields", {}), FIELDS, f"{where}, fields")
        if s.get("item") and not {"name", "price"} <= s.get("fields", {}).keys():
            raise ConfigError(f"{where}: with item, fields.name and fields.price are needed")
        shops.append(Shop(**{**s, "start": start}))
    if not shops:
        raise ConfigError(f"{path}: there is no [[shop]] to watch")
    if len({s.name for s in shops}) < len(shops):
        raise ConfigError(f"{path}: two shops have the same name")
    if w.get("language", "en") not in LANGUAGES:
        raise ConfigError(f"[watch] language: one of {', '.join(LANGUAGES)}")
    own = load_own(path.parent / raw["own"]["file"]) if raw.get("own", {}).get("file") else []
    mail = n.get("email_to", [])
    return Config(
        shops=shops,
        own=own,
        database=path.parent / w.get("database", "shelfwatch.db"),
        language=w.get("language", "en"),
        currency=w.get("currency", "EUR"),
        every=duration(w.get("every", "6h")),
        delay=float(w.get("delay", 1.5)),
        alert_percent=float(w.get("alert_percent", 1)),
        telegram_chat=str(n.get("telegram_chat", "")),
        email_to=[mail] if isinstance(mail, str) else mail,
        webhook=n.get("webhook", ""),
    )
