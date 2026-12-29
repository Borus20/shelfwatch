"""History in one SQLite file, and the rules that turn two looks at a shop into a list of changes."""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .extract import Offer

SCHEMA = """
CREATE TABLE IF NOT EXISTS shop (
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS product (
  id INTEGER PRIMARY KEY,
  shop INTEGER NOT NULL REFERENCES shop,
  key TEXT NOT NULL,
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  ean TEXT NOT NULL,
  cents INTEGER,
  in_stock INTEGER NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  missing INTEGER NOT NULL DEFAULT 0,
  gone INTEGER NOT NULL DEFAULT 0,
  doubtful INTEGER,
  UNIQUE (shop, key)
);
CREATE TABLE IF NOT EXISTS price (
  product INTEGER NOT NULL REFERENCES product,
  at TEXT NOT NULL,
  cents INTEGER,
  in_stock INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS price_product ON price (product, at);
CREATE TABLE IF NOT EXISTS event (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  shop INTEGER NOT NULL REFERENCES shop,
  product INTEGER REFERENCES product,
  kind TEXT NOT NULL,
  old INTEGER,
  new INTEGER,
  note TEXT NOT NULL DEFAULT '',
  sent INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS run (
  id INTEGER PRIMARY KEY,
  shop INTEGER NOT NULL REFERENCES shop,
  at TEXT NOT NULL,
  seconds REAL NOT NULL,
  seen INTEGER NOT NULL,
  state TEXT NOT NULL,
  note TEXT NOT NULL
);
"""
DOUBT = 60  # percent: a price that jumps further has to be seen twice before it counts
GONE_AFTER = 2  # a product is gone when it is missing this many times in a row


def stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Summary:
    shop: str
    seen: int
    state: str  # ok, partly, failed
    note: str
    events: int


class Store:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def shop(self, name: str) -> int:
        self.db.execute("INSERT OR IGNORE INTO shop (name) VALUES (?)", (name,))
        return self.db.execute("SELECT id FROM shop WHERE name = ?", (name,)).fetchone()[0]

    def record(
        self,
        shop_name: str,
        offers: Iterable[Offer],
        at: datetime,
        *,
        seconds: float = 0,
        error: str = "",
        problems: Iterable[str] = (),
    ) -> Summary:
        """Saves one look at a shop, in one transaction."""
        now, offers, problems = stamp(at), {o.key: o for o in offers}, list(problems)
        with self.db:
            shop, events = self.shop(shop_name), 0

            def event(
                kind: str, product: int | None = None, old: int | None = None, new: int | None = None, note: str = ""
            ) -> None:
                nonlocal events
                events += 1
                self.db.execute(
                    "INSERT INTO event (at, shop, product, kind, old, new, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (now, shop, product, kind, old, new, note),
                )

            known = {r["key"]: r for r in self.db.execute("SELECT * FROM product WHERE shop = ?", (shop,))}
            before = self.db.execute(
                "SELECT state FROM run WHERE shop = ? ORDER BY id DESC LIMIT 1", (shop,)
            ).fetchone()
            active = sum(not r["gone"] for r in known.values())
            priced = sum(o.cents is not None for o in offers.values())
            # Half of the shop has vanished overnight, or half of the prices cannot be read:
            # far more likely the page has changed.
            if not error and active >= 4 and len(offers) < active / 2:
                error = f"only {len(offers)} of {active} products found: has the page changed?"
            elif not error and offers and priced < len(offers) / 2:
                error = f"only {priced} of {len(offers)} prices could be read: has the page changed?"
            elif not error and not offers and not active:
                error = "no products found: check the selectors"
            state = "failed" if error else "partly" if problems else "ok"
            if not error:
                first_look = not known
                for o in offers.values():
                    old = known.get(o.key)
                    if old is None:
                        pid = self.db.execute(
                            """INSERT INTO product (shop, key, name, url, ean, cents, in_stock, first_seen, last_seen)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (shop, o.key, o.name, o.url, o.ean, o.cents, o.in_stock, now, now),
                        ).lastrowid
                        self._price(pid, now, o.cents, o.in_stock)
                        if not first_look:
                            event("new", pid, new=o.cents)
                        continue
                    pid, cents, doubtful = old["id"], o.cents, None
                    if cents is None:
                        cents = old["cents"]  # one unreadable price: keep the last one
                    elif (
                        old["cents"]
                        and abs(cents - old["cents"]) * 100 > DOUBT * old["cents"]
                        and old["doubtful"] != cents
                    ):
                        cents, doubtful = old["cents"], cents
                    if old["gone"]:
                        event("back", pid, new=cents)
                    if cents != old["cents"]:
                        event("price", pid, old["cents"], cents)
                    if bool(old["in_stock"]) != o.in_stock:
                        event("in_stock" if o.in_stock else "out_of_stock", pid, new=cents)
                    if cents != old["cents"] or bool(old["in_stock"]) != o.in_stock or old["gone"]:
                        self._price(pid, now, cents, o.in_stock)
                    self.db.execute(
                        """UPDATE product SET name = ?, url = ?, ean = ?, cents = ?, in_stock = ?, last_seen = ?,
                        missing = 0, gone = 0, doubtful = ? WHERE id = ?""",
                        (o.name, o.url, o.ean or old["ean"], cents, o.in_stock, now, doubtful, pid),
                    )
                if state == "ok":
                    for key, old in known.items():
                        if key in offers or old["gone"]:
                            continue
                        gone = old["missing"] + 1 >= GONE_AFTER
                        self.db.execute(
                            "UPDATE product SET missing = missing + 1, gone = ? WHERE id = ?", (gone, old["id"])
                        )
                        if gone:
                            event("gone", old["id"], old=old["cents"])
                            self._price(old["id"], now, None, False)
            if error and (before is None or before["state"] != "failed"):
                event("trouble", note=error)  # said once, not on every run
            elif not error and before is not None and before["state"] == "failed":
                event("recovered")
            note = error or "; ".join(problems[:3]) + (f" (+{len(problems) - 3})" if len(problems) > 3 else "")
            self.db.execute(
                "INSERT INTO run (shop, at, seconds, seen, state, note) VALUES (?, ?, ?, ?, ?, ?)",
                (shop, now, seconds, len(offers), state, note),
            )
        return Summary(shop_name, len(offers), state, note, events)

    def _price(self, product: int, at: str, cents: int | None, in_stock: bool) -> None:
        self.db.execute(
            "INSERT INTO price (product, at, cents, in_stock) VALUES (?, ?, ?, ?)", (product, at, cents, in_stock)
        )

    def shops(self) -> list[sqlite3.Row]:
        """Shops with their last run."""
        return self.db.execute("""SELECT s.id, s.name, r.at, r.state, r.note, r.seen, r.seconds
            FROM shop s LEFT JOIN run r ON r.id = (SELECT max(id) FROM run WHERE shop = s.id)
            ORDER BY s.id""").fetchall()

    def products(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM product ORDER BY shop, name").fetchall()

    def history(self, products: Iterable[int]) -> list[sqlite3.Row]:
        ids = list(products)
        return self.db.execute(
            f"SELECT * FROM price WHERE product IN ({','.join('?' * len(ids))}) ORDER BY product, at, rowid", ids
        ).fetchall()

    def events(self, limit: int = 200, unsent: bool = False) -> list[sqlite3.Row]:
        return self.db.execute(
            f"""SELECT e.*, s.name AS shop_name, p.name, p.url
            FROM event e JOIN shop s ON s.id = e.shop LEFT JOIN product p ON p.id = e.product
            {'WHERE e.sent = 0' if unsent else ''} ORDER BY e.id DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def mark_sent(self, last_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE event SET sent = 1 WHERE id <= ? AND sent = 0", (last_id,))
