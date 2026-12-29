"""Commands: init, check, run, watch, report, serve, demo."""

import argparse
import logging
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .config import Config, ConfigError, load
from .extract import visit
from .fetch import Fetcher, FetchError
from .notify import notify
from .prices import money
from .report import describe, excel
from .run import run
from .store import Store
from .texts import LANGUAGES


def look_once(cfg: Config) -> bool:
    store = Store(cfg.database)
    try:
        results = run(store, cfg)
        for r in results:
            print(f"{r.shop}: {r.state}, {r.seen} products, {r.events} changes" + (f" ({r.note})" if r.note else ""))
        for e in reversed(store.events(1000, unsent=True)):
            print("  " + describe(e, cfg))
        notify(store, cfg)
        return all(r.state != "failed" for r in results)
    finally:
        store.close()


def check(cfg: Config) -> bool:
    """Reads the first products of every shop and shows them, saving nothing."""
    good = True
    for shop in cfg.shops:
        print(f"\n{shop.name}")
        problems, n = [], 0
        try:
            for o in visit(shop, Fetcher(cfg.delay), problems):
                n += 1
                print(
                    f"  {money(o.cents, cfg.language, cfg.currency) or 'NO PRICE':>12}  {o.name}"
                    + ("" if o.in_stock else "  [sold out]")
                )
                if n == 8:
                    break
        except FetchError as e:
            problems.append(str(e))
        for p in problems[:5]:
            print("  !", p)
        if not n:
            print("  ! no products found: check the selectors")
        good &= n > 0
    return good


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser("shelfwatch", description="Watches prices in other shops and tells you what changed.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-c", "--config", type=Path, default=Path("shelfwatch.toml"))
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="write an example shelfwatch.toml")
    sub.add_parser("check", help="try the selectors: show a few products of every shop, save nothing")
    sub.add_parser("run", help="look at every shop once and send what changed")
    sub.add_parser("watch", help="keep looking, as often as the config says")
    sub.add_parser("report", help="write the Excel report").add_argument(
        "file", nargs="?", type=Path, default=Path("shelfwatch.xlsx")
    )
    for name, text in (
        ("serve", "show the comparison in the browser"),
        ("demo", "three made-up shops and a month of prices, no internet needed"),
    ):
        s = sub.add_parser(name, help=text)
        s.add_argument("--port", type=int, default=8080)
        s.add_argument("--host", default="127.0.0.1")
        if name == "demo":
            s.add_argument("--language", choices=tuple(LANGUAGES), default="en")
            s.add_argument("--no-serve", action="store_true", help="only write the files")
    a = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(
        level=logging.INFO if a.verbose else logging.WARNING, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        if a.cmd == "init":
            source = Path(__file__).parent / "examples"
            for f in ("shelfwatch.toml", "my-prices.csv"):
                if Path(f).exists():
                    print(f"{f} is already there, left as it is")
                else:
                    shutil.copy(source / f, f)
                    print(f"{f} written")
            return 0
        if a.cmd == "demo":
            from .demo import month

            cfg = month(Path("demo"), a.language)
            print(f"A month of prices is in {cfg.database}")
            if a.no_serve:
                return 0
        else:
            cfg = load(a.config)
        if a.cmd == "check":
            return 0 if check(cfg) else 1
        if a.cmd == "run":
            return 0 if look_once(cfg) else 1
        if a.cmd == "watch":
            while True:
                started = time.monotonic()
                print(datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
                look_once(cfg)
                time.sleep(max(1, cfg.every - (time.monotonic() - started)))
        if a.cmd == "report":
            store = Store(cfg.database)
            try:
                excel(store, cfg, a.file)
            finally:
                store.close()
            print(f"{a.file} written")
            return 0
        from .web import server

        with server(cfg, a.host, a.port) as s:
            print(f"http://{a.host}:{a.port}  (Ctrl+C stops it)")
            s.serve_forever()
    except ConfigError as e:
        print(f"shelfwatch: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0
