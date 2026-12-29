"""Products out of web pages: by CSS selectors on lists, by schema.org data on product pages."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from .config import Shop
from .fetch import Fetcher, FetchError, Page
from .prices import parse_price


@dataclass
class Offer:
    key: str  # what identifies the product inside this shop
    name: str
    cents: int | None
    url: str = ""
    ean: str = ""
    in_stock: bool = True


def pick(node: Tag, spec: str) -> str:
    """Reads one part of a product.

    ".price" is the text of the first match, "a@href" an attribute, "@data-ean" one of the node itself,
    "x || y" a second choice."""
    for one in spec.split("||"):
        css, _, attr = one.strip().partition("@")
        found = node.select_one(css) if css else node
        if found is None:
            continue
        value = found.get(attr, "") if attr else found.get_text(" ", strip=True)
        value = " ".join(value) if isinstance(value, list) else value
        if value and value.strip():
            return " ".join(value.split())
    return ""


def _key(url: str, ean: str, name: str) -> str:
    u = urlsplit(urldefrag(url)[0])
    return u.path + (f"?{u.query}" if u.query else "") if url else ean or name.lower()


def from_list(page: Page, soup: BeautifulSoup, shop: Shop) -> Iterator[Offer]:
    for node in soup.select(shop.item):
        get = lambda f: pick(node, shop.fields[f]) if f in shop.fields else ""
        name = get("name")
        if not name:
            continue
        url, ean, stock = get("url"), re.sub(r"\D", "", get("ean")), get("stock").lower()
        url = urljoin(page.url, url) if url else ""
        if urlsplit(url).scheme not in ("http", "https"):  # a page must not smuggle in a javascript: link
            url = ""
        yield Offer(
            _key(url, ean, name),
            name,
            parse_price(get("price")),
            url,
            ean,
            not any(w.lower() in stock for w in shop.out_of_stock),
        )


def _walk(data) -> Iterator[dict]:
    if isinstance(data, list):
        for x in data:
            yield from _walk(x)
    elif isinstance(data, dict):
        yield data
        for k in ("@graph", "mainEntity", "itemListElement", "item"):
            if k in data:
                yield from _walk(data[k])


def from_schema(page: Page, soup: BeautifulSoup) -> Offer | None:
    """The data shops publish for search engines. It outlives most redesigns."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        for d in _walk(data):
            kind = d.get("@type")
            if "Product" not in (kind if isinstance(kind, list) else [kind]) or not d.get("name"):
                continue
            offers = d.get("offers") or {}
            offers = offers if isinstance(offers, list) else [offers]
            best = min(
                (o for o in offers if isinstance(o, dict)),
                key=lambda o: parse_price(str(o.get("price", o.get("lowPrice", "")))) or 1 << 60,
                default={},
            )
            price = best.get("price", best.get("lowPrice"))
            # schema.org numbers always have a point: 1.299 is one euro thirty, not a thousand
            cents = (
                round(float(price) * 100) if re.fullmatch(r"\d+(\.\d+)?", str(price)) else parse_price(str(price or ""))
            )
            ean = next((str(d[k]) for k in ("gtin13", "gtin", "gtin14", "gtin12", "gtin8") if d.get(k)), "")
            stock = str(best.get("availability", "")).rsplit("/", 1)[-1]
            return Offer(
                _key(page.url, ean, d["name"]),
                " ".join(str(d["name"]).split()),
                cents,
                page.url,
                re.sub(r"\D", "", ean),
                stock not in ("OutOfStock", "SoldOut", "Discontinued"),
            )
    return None


def visit(shop: Shop, fetcher: Fetcher, problems: list[str]) -> Iterator[Offer]:
    """Everything the shop shows.

    What could not be read goes to `problems`; if a list page is lost, FetchError says so."""
    seen_pages: set[str] = set()
    seen_links: set[str] = set()
    for start in shop.start:
        url: str | None = start
        while url and url not in seen_pages and len(seen_pages) < shop.max_pages:
            seen_pages.add(url)
            page = fetcher.get(url)
            soup = BeautifulSoup(page.text, "lxml")
            if shop.item:
                yield from from_list(page, soup, shop)
            elif shop.follow:
                for a in soup.select(shop.follow):
                    link = urldefrag(urljoin(page.url, a.get("href", "")))[0]
                    if link in seen_links or urlsplit(link).netloc != urlsplit(page.url).netloc:
                        continue
                    seen_links.add(link)
                    try:
                        product = fetcher.get(link)
                        offer = from_schema(product, BeautifulSoup(product.text, "lxml"))
                    except FetchError as e:
                        problems.append(str(e))
                        continue
                    if offer:
                        yield offer
                    else:
                        problems.append(f"{link}: no product data on the page")
            else:
                offer = from_schema(page, soup)
                if offer:
                    yield offer
                else:
                    problems.append(f"{url}: no product data on the page")
            more = pick(soup, shop.next + "@href") if shop.next else ""
            url = urljoin(page.url, more) if more else None
