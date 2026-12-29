"""Prices and names as shops write them."""
from __future__ import annotations

import re
import unicodedata

_NUMBER = re.compile(r"\d[\d.,'’\s]*(?:[.,]\s?[-–—]+)?")


def parse_price(text: str | None) -> int | None:
    """Cents from "1.234,50 €", "$1,299.00", "ab 12,90 EUR", "1 299 ₽", "15,-" or None."""
    if not text:
        return None
    text = re.sub(r"[\u00a0\u202f\u2009]", " ", str(text))
    m = _NUMBER.search(text)
    if not m:
        return None
    s = re.sub(r"[.,]\s?[-–—]+$", "", m[0].strip())
    # "12,90 15,90": the space separates two prices, "1 299" does not
    parts = s.split()
    s = parts[0]
    for p in parts[1:]:
        if re.fullmatch(r"\d{3}(?:[.,]\d{1,2})?", p) and re.fullmatch(r"[\d ]{1,11}", s):
            s += p
        else:
            break
    s = re.sub(r"['’]", "", s).rstrip(".,")
    last = max(s.rfind("."), s.rfind(","))
    if last < 0:
        return int(s) * 100
    whole, cents = re.sub(r"[.,]", "", s[:last]), s[last + 1:]
    if len(cents) == 3 and s[:last].lstrip("0"):  # 1.299 or 1,299: thousands
        return int(whole + cents) * 100
    up = len(cents) > 2 and cents[2] >= "5"
    return int(whole or 0) * 100 + int(cents[:2].ljust(2, "0")) + up


def money(cents: int | None, language: str = "en", currency: str = "EUR") -> str:
    if cents is None:
        return ""
    sign, cents = "−" if cents < 0 else "", abs(cents)
    whole, rest = f"{cents // 100:,}", f"{cents % 100:02}"
    symbol = {"EUR": "€", "USD": "$", "GBP": "£", "RUB": "₽", "CHF": "CHF"}.get(currency, currency)
    if language == "en":
        return f"{sign}{symbol}{whole}.{rest}" if len(symbol) == 1 else f"{sign}{symbol} {whole}.{rest}"
    return f"{sign}{whole.replace(',', '.' if language == 'de' else ' ')},{rest} {symbol}"


_UNITS = {"kg": ("g", 1000), "g": ("g", 1), "gr": ("g", 1), "l": ("ml", 1000), "ml": ("ml", 1), "cl": ("ml", 10), "г": ("g", 1), "кг": ("g", 1000), "л": ("ml", 1000), "мл": ("ml", 1)}


def tokens(name: str) -> tuple[frozenset[str], frozenset[str]]:
    """Words and quantities of a product name: "Kenya AA, 0,25 kg" gives {kenya, aa} and {250g}."""
    s = unicodedata.normalize("NFKD", name.lower()).replace("ß", "ss")
    s = "".join(c for c in s if not unicodedata.combining(c))
    sizes = set()

    def size(m: re.Match) -> str:
        unit, factor = _UNITS[m[2]]
        sizes.add(f"{round(float(m[1].replace(',', '.')) * factor)}{unit}")
        return " "

    s = re.sub(r"(\d+(?:[.,]\d+)?)\s*(kg|gr|g|ml|cl|l|кг|г|мл|л)\b", size, s)
    return frozenset(re.findall(r"\w+", s)), frozenset(sizes)


def similarity(a: str, b: str) -> float:
    """0 to 1. Different quantities are different products, however alike the words are."""
    (wa, sa), (wb, sb) = tokens(a), tokens(b)
    if sa and sb and sa != sb or not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)
