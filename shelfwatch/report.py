"""The Excel report and the words for a change."""

from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .compare import compare
from .config import Config
from .prices import SYMBOLS, WHOLE_ONLY, money
from .store import Store
from .texts import RIGHT_TO_LEFT, TEXTS


def describe(e, cfg: Config) -> str:
    """One change as a line of text."""
    t = TEXTS[cfg.language]
    rtl = cfg.language in RIGHT_TO_LEFT

    def piece(text: str) -> str:
        """Names and prices keep their own direction inside a right-to-left line."""
        return f"\u2068{text}\u2069" if rtl else text

    def price(cents: int) -> str:
        return piece(money(cents, cfg.language, cfg.currency))

    line = ("\u200f" if rtl else "") + piece(e["shop_name"]) + ": "
    if e["product"] is None:
        return line + t[e["kind"]] + (f" ({piece(e['note'])})" if e["note"] else "")
    line += piece(e["name"]) + ", "
    if e["kind"] != "price":
        line += t["new_product" if e["kind"] == "new" else e["kind"]]
        worth_a_price = e["new"] is not None and e["kind"] in ("new", "back", "in_stock")
        return line + (f", {price(e['new'])}" if worth_a_price else "")
    if e["old"] is None:
        return line + price(e["new"])
    percent = (e["new"] - e["old"]) / e["old"] * 100 if e["old"] else 0
    change = f"{percent:+.0f}%".replace("-", "−")
    return f"{line}{price(e['old'])} {'←' if rtl else '→'} {price(e['new'])} ({piece(change)})"


def worth_telling(e, cfg: Config) -> bool:
    return e["kind"] != "price" or not e["old"] or abs(e["new"] - e["old"]) * 100 >= cfg.alert_percent * e["old"]


def _safe(value):
    """Text from a web page must not become a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value


def _number_format(cfg: Config) -> str:
    """Excel puts in the separators of its own language; the place of the symbol follows ours."""
    number = "#,##0" if cfg.currency in WHOLE_ONLY else "#,##0.00"
    symbol = f'"{SYMBOLS.get(cfg.currency, cfg.currency)}"'
    in_front = not money(100, cfg.language, cfg.currency)[0].isdigit()
    return f"{symbol} {number}" if in_front else f"{number} {symbol}"


def _sheet(book: Workbook, title: str, head: list[str], widths: list[int]):
    ws = book.create_sheet(title)
    ws.append(head)
    for c, w in zip(ws[1], widths):
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1D2327")
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c.column)].width = w
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "B2"
    return ws


def excel(store: Store, cfg: Config, target: Path | BinaryIO) -> None:
    t, book, shops = TEXTS[cfg.language], Workbook(), store.shops()
    book.remove(book.active)
    fmt = _number_format(cfg)
    names = {s["id"]: s["name"] for s in shops}
    day = lambda s: datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    tag, grey = PatternFill("solid", fgColor="FFD400"), Font(color="8A9299", strike=True)

    ws = _sheet(
        book, t["compare"], [t["product"], t["mine"], *names.values(), t["place"]], [44, 12, *[16] * len(names), 30]
    )
    for r in compare(store, cfg):
        low, above = r.low, r.above
        place = (
            t["not_mine"]
            if r.own is None
            else (
                t["alone"]
                if above is None
                else t["cheapest"] if above < 0 else t["same"] if above == 0 else t["above"].format(p=f"{above:.0f}")
            )
        )
        ws.append(
            [
                _safe(r.name),
                r.own.cents / 100 if r.own else None,
                *[
                    r.offers[i]["cents"] / 100 if i in r.offers and r.offers[i]["cents"] is not None else None
                    for i in names
                ],
                place,
            ]
        )
        for col, i in enumerate(names, 3):
            c, p = ws.cell(ws.max_row, col), r.offers.get(i)
            if p and p["url"]:
                c.hyperlink = p["url"]
            if p and not p["in_stock"]:
                c.font = grey
            elif p and low is not None and p["cents"] == low:
                c.fill = tag
        for col in range(2, 3 + len(names)):
            ws.cell(ws.max_row, col).number_format = fmt

    ws = _sheet(
        book,
        t["changes"],
        [t["when"], t["shop"], t["product"], t["what"], t["old"], t["new"], t["diff"]],
        [18, 20, 44, 26, 12, 12, 10],
    )
    for e in store.events(100_000):
        kind = (
            ("price_up" if (e["new"] or 0) > (e["old"] or 0) else "price_down")
            if e["kind"] == "price"
            else "new_product" if e["kind"] == "new" else e["kind"]
        )
        ws.append(
            [
                day(e["at"]),
                _safe(e["shop_name"]),
                _safe(e["name"] or e["note"]),
                t[kind],
                e["old"] and e["old"] / 100,
                e["new"] and e["new"] / 100,
                (e["new"] - e["old"]) / e["old"] if e["kind"] == "price" and e["old"] else None,
            ]
        )
        row = ws.max_row
        ws.cell(row, 1).number_format = "yyyy-mm-dd hh:mm"
        ws.cell(row, 5).number_format = ws.cell(row, 6).number_format = fmt
        ws.cell(row, 7).number_format = "+0%;-0%"

    ws = _sheet(
        book, t["history"], [t["day"], t["shop"], t["product"], t["price"], t["in_stock"]], [18, 20, 44, 12, 18]
    )
    products = {p["id"]: p for p in store.products()}
    for h in store.db.execute("SELECT * FROM price ORDER BY at, rowid LIMIT 1000000"):
        p = products[h["product"]]
        ws.append(
            [day(h["at"]), _safe(names[p["shop"]]), _safe(p["name"]), h["cents"] and h["cents"] / 100, h["in_stock"]]
        )
        ws.cell(ws.max_row, 1).number_format = "yyyy-mm-dd hh:mm"
        ws.cell(ws.max_row, 4).number_format = fmt
    for ws in book:
        ws.sheet_view.rightToLeft = cfg.language in RIGHT_TO_LEFT
        ws.auto_filter.ref = ws.dimensions
    book.save(target)
