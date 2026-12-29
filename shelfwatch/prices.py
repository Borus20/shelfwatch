"""Prices and names as shops write them."""

import re
import unicodedata

_ARABIC = str.maketrans("٬٫", ",.")
_NUMBER = re.compile(r"\d[\d.,'’\s]*(?:[.,]\s?[-–—]+)?")


def parse_price(text: str | None) -> int | None:
    """Cents from "1.234,50 €", "$1,299.00", "ab 12,90 EUR", "1 299 ₽", "15,-" or None."""
    if not text:
        return None
    text = re.sub(r"[\u00a0\u202f\u2009]", " ", unicodedata.normalize("NFKC", str(text)).translate(_ARABIC))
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
    whole, cents = re.sub(r"[.,]", "", s[:last]), s[last + 1 :]
    if len(cents) == 3 and s[:last].lstrip("0"):  # 1.299 or 1,299: thousands
        return int(whole + cents) * 100
    up = len(cents) > 2 and cents[2] >= "5"
    return int(whole or 0) * 100 + int(cents[:2].ljust(2, "0")) + up


# thousands, decimals, and whether the symbol goes in front
_STYLE = {
    "en": (",", ".", "{symbol}{number}"),
    "zh": (",", ".", "{symbol}{number}"),
    "ja": (",", ".", "{symbol}{number}"),
    "ko": (",", ".", "{symbol}{number}"),
    "hi": (",", ".", "{symbol}{number}"),
    "ar": (",", ".", "{number}\u00a0{symbol}"),
    "tr": (".", ",", "{symbol}{number}"),
    "pt": (".", ",", "{symbol}\u00a0{number}"),
    "id": (".", ",", "{symbol}\u00a0{number}"),
    "de": (".", ",", "{number}\u00a0{symbol}"),
    "es": (".", ",", "{number}\u00a0{symbol}"),
    "it": (".", ",", "{number}\u00a0{symbol}"),
    "fr": ("\u202f", ",", "{number}\u00a0{symbol}"),
    "ru": ("\u202f", ",", "{number}\u00a0{symbol}"),
}
SYMBOLS = {
    "EUR": "€",
    "USD": "$",
    "GBP": "£",
    "JPY": "¥",
    "CNY": "¥",
    "KRW": "₩",
    "INR": "₹",
    "RUB": "₽",
    "TRY": "₺",
    "BRL": "R$",
    "IDR": "Rp",
    "PLN": "zł",
}
WHOLE_ONLY = {"JPY", "KRW", "IDR", "VND", "CLP", "ISK"}  # currencies whose prices have no cents


def grouped(number: int, language: str) -> str:
    """1234567 as 1,234,567 or 1.234.567; in Hindi as 12,34,567."""
    mark = _STYLE[language][0]
    if language != "hi" or number < 100_000:
        return f"{number:,}".replace(",", mark)
    head, tail = divmod(number, 1000)
    return re.sub(r"(?<=\d)(?=(\d\d)+$)", mark, str(head)) + f"{mark}{tail:03}"


def money(cents: int | None, language: str = "en", currency: str = "EUR") -> str:
    if cents is None:
        return ""
    _, point, pattern = _STYLE[language]
    sign, cents = "−" if cents < 0 else "", abs(cents)
    if currency in WHOLE_ONLY:
        number = grouped(round(cents / 100), language)
    else:
        number = f"{grouped(cents // 100, language)}{point}{cents % 100:02}"
    symbol = SYMBOLS.get(currency, currency)
    if len(symbol) > 2 and pattern.startswith("{symbol}{"):
        symbol += "\u00a0"
    return sign + pattern.format(symbol=symbol, number=number)


# what a unit is counted in, and how many of those it holds
_UNITS = {
    "kg": ("g", 1000),
    "g": ("g", 1),
    "gr": ("g", 1),
    "oz": ("g", 28.3495),
    "lb": ("g", 453.592),
    "lbs": ("g", 453.592),
    "l": ("ml", 1000),
    "cl": ("ml", 10),
    "ml": ("ml", 1),
    "fl oz": ("ml", 29.5735),
    "кг": ("g", 1000),
    "г": ("g", 1),
    "гр": ("g", 1),
    "л": ("ml", 1000),
    "мл": ("ml", 1),
    "公斤": ("g", 1000),
    "千克": ("g", 1000),
    "克": ("g", 1),
    "毫升": ("ml", 1),
    "升": ("ml", 1000),
    # without the voicing marks, which tokens() drops like any other accent
    "キロクラム": ("g", 1000),
    "クラム": ("g", 1),
    "ミリリットル": ("ml", 1),
    "リットル": ("ml", 1000),
}
_LETTERS = "|".join(sorted((u for u in _UNITS if u < "\u3000"), key=len, reverse=True))
_SIGNS = "|".join(u for u in _UNITS if u >= "\u3000")
_SIZE = re.compile(rf"(\d+(?:[.,]\d+)?)\s*(?:({_LETTERS})\b|({_SIGNS}))")
_UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]+")


def _pairs(m: re.Match) -> str:
    """Japanese and Chinese put no spaces between words, so neighbouring characters are compared instead."""
    s = m[0]
    return " " + " ".join(s[i : i + 2] for i in range(max(1, len(s) - 1))) + " "


def tokens(name: str) -> tuple[frozenset[str], frozenset[str]]:
    """Words and quantities of a product name: "Kenya AA, 0,25 kg" gives {kenya, aa} and {250g}."""
    s = unicodedata.normalize("NFKD", name.lower()).replace("ß", "ss")
    s = "".join(c for c in s if not unicodedata.combining(c))
    sizes = set()

    def size(m: re.Match) -> str:
        unit, factor = _UNITS[m[2] or m[3]]
        sizes.add(f"{round(float(m[1].replace(',', '.')) * factor)}{unit}")
        return " "

    s = _UNSPACED.sub(_pairs, _SIZE.sub(size, s))
    return frozenset(re.findall(r"\w+", s)), frozenset(sizes)


def similarity(a: str, b: str) -> float:
    """0 to 1. Different quantities are different products, however alike the words are."""
    (wa, sa), (wb, sb) = tokens(a), tokens(b)
    if sa and sb and sa != sb or not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)
