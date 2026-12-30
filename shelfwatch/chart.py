"""The price history of one product as a drawing: coordinates for the template, points for the pointer."""

import json
import math
from datetime import datetime, timedelta

from markupsafe import Markup

from .compare import Row
from .config import Config
from .prices import money
from .store import Store
from .texts import TEXTS

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
SHORT_DATE = {
    "en": "%d %b",
    "de": "%d.%m.",
    "ru": "%d.%m",
    "tr": "%d.%m",
    "zh": "%m/%d",
    "ja": "%m/%d",
    "ko": "%m/%d",
}


def _time(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def ticks(low: float, high: float) -> list[float]:
    """Four to six round numbers that enclose the range."""
    raw = ((high - low) or high or 1) / 4
    unit = 10.0 ** math.floor(math.log10(raw))
    step = next(m * unit for m in (1, 2, 2.5, 5, 10) if m * unit >= raw * 0.999)
    return [round(step * i, 6) for i in range(math.floor(low / step), math.ceil(high / step) + 1)]


def chart(row: Row, store: Store, cfg: Config, names: dict[int, str]) -> dict | None:
    """Coordinates for the template and points for the pointer.

    A price holds until the next change, so the lines are steps."""
    if len(names) > 8:
        names = dict(list(names.items())[:8])
    history: dict[int, list] = {}
    shop_of = {p["id"]: s for s, p in row.offers.items() if s in names}
    for h in store.history(shop_of):
        history.setdefault(shop_of[h["product"]], []).append(h)
    prices = [h["cents"] for hs in history.values() for h in hs if h["cents"] is not None] + (
        [row.own.cents] if row.own else []
    )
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
            begin = "V" if pen else f"M{x(_time(p['at']))} "
            path += f"{begin}{y(p['cents'])}H{x(_time(n['at']) if n else t1)}"
            pen, end = True, p["cents"]
        lines.append(
            {
                "name": names[shop],
                "color": SERIES[order.index(shop)],
                "path": path,
                "y": y(end) if end is not None else None,
                "last": hs[-1]["cents"],
                "points": [
                    [
                        int((_time(p["at"]) - t0).total_seconds()),
                        money(p["cents"], cfg.language, cfg.currency),
                        p["in_stock"],
                    ]
                    for p in hs
                ],
            }
        )
    if row.own:
        lines.append(
            {
                "name": TEXTS[cfg.language]["mine"],
                "color": "#1d2327",
                "path": f"M{left} {y(row.own.cents)}H{w - right}",
                "dash": True,
                "y": y(row.own.cents),
                "last": row.own.cents,
                "points": [[0, money(row.own.cents, cfg.language, cfg.currency), 1]],
            }
        )
    labels = sorted((s for s in lines if s["y"] is not None and s["last"] is not None), key=lambda s: s["y"])
    for i, s in enumerate(labels):
        s["label"] = max(s["y"], labels[i - 1]["label"] + 17) if i else s["y"]
    over = labels[-1]["label"] - (h - bottom) if labels else 0
    for s in reversed(labels):  # pushed below the plot: move the pile up again
        if over > 0:
            s["label"] -= over
    days = (t1 - t0) / 5
    return {
        "w": w,
        "h": h,
        "left": left,
        "right": w - right,
        "top": top,
        "bottom": h - bottom,
        "lines": lines,
        "ys": [(y(v * 100), money(round(v * 100), cfg.language, cfg.currency)) for v in ys],
        "xs": [(x(t0 + days * i), (t0 + days * i).strftime(SHORT_DATE.get(cfg.language, "%d/%m"))) for i in range(6)],
        "data": Markup(
            json.dumps(
                {
                    "t0": int(t0.timestamp()),
                    "span": (t1 - t0).total_seconds(),
                    "left": left,
                    "right": w - right,
                    "w": w,
                    "lines": [{"n": s["name"], "c": s["color"], "p": s["points"]} for s in lines],
                }
            ).replace("<", "\\u003c")
        ),
    }
