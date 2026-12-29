"""Puts the same product from different shops into one row, next to your own price."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from .config import Config, Own
from .prices import similarity, tokens
from .store import Store

ALIKE = 0.72


@dataclass
class Row:
    name: str
    ean: str = ""
    own: Own | None = None
    offers: dict[int, sqlite3.Row] = field(default_factory=dict)   # shop id: product

    @property
    def low(self) -> int | None:
        """The lowest price somebody else really sells at."""
        return min((p["cents"] for p in self.offers.values() if p["in_stock"] and p["cents"] is not None), default=None)

    @property
    def above(self) -> float | None:
        """How many percent my price is above the lowest one; negative when I am cheaper."""
        return None if self.own is None or not self.low else (self.own.cents - self.low) / self.low * 100


def compare(store: Store, cfg: Config) -> list[Row]:
    rows = [Row(o.name, o.ean, o) for o in cfg.own]
    by_ean = {r.ean: r for r in rows if r.ean}
    words: dict[str, set[int]] = {}

    def learn(i: int, name: str) -> None:
        for w in tokens(name)[0]:
            words.setdefault(w, set()).add(i)

    for i, r in enumerate(rows):
        learn(i, r.name)
    # products with a barcode first: it settles the question; then the names, most alike first
    rest, claims = [], []
    for p in store.products():
        if p["gone"]:
            continue
        r = by_ean.get(p["ean"]) if p["ean"] else None
        if r and p["shop"] not in r.offers:
            r.offers[p["shop"]] = p
        else:
            rest.append(p)
    taken: set[int] = set()
    for p in rest:
        for i in set().union(*(words.get(w, set()) for w in tokens(p["name"])[0])):
            if rows[i].ean and p["ean"] and rows[i].ean != p["ean"]:
                continue
            if (s := similarity(p["name"], rows[i].name)) >= ALIKE:
                claims.append((-s, i, p["id"], p))
    for _, i, pid, p in sorted(claims, key=lambda c: c[:3]):
        if pid not in taken and p["shop"] not in rows[i].offers:
            rows[i].offers[p["shop"]] = p
            taken.add(pid)
    # what is left is grouped among itself
    for p in rest:
        if p["id"] in taken:
            continue
        best, score = None, ALIKE
        for i in set().union(*(words.get(w, set()) for w in tokens(p["name"])[0])):
            r = rows[i]
            if r.own or p["shop"] in r.offers or r.ean and p["ean"] and r.ean != p["ean"]:
                continue
            if (s := similarity(p["name"], r.name)) >= score:
                best, score = r, s
        if best is None:
            best = Row(p["name"], p["ean"])
            rows.append(best)
            learn(len(rows) - 1, p["name"])
        best.offers[p["shop"]] = p
    return rows
