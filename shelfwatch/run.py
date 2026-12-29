"""One look at every shop."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .config import Config, Shop
from .extract import visit
from .fetch import Fetcher, FetchError
from .store import Store, Summary

log = logging.getLogger(__name__)


def look(shop: Shop, fetcher: Fetcher) -> tuple[list, list[str], str, float]:
    started, offers, problems, error = time.monotonic(), [], [], ""
    try:
        offers = list(visit(shop, fetcher, problems))
    except FetchError as e:
        error = str(e)
    except Exception as e:  # one strange shop must not stop the others
        log.exception("%s", shop.name)
        error = f"{type(e).__name__}: {e}"
    return offers, problems, error, time.monotonic() - started


def run(store: Store, cfg: Config, at: datetime | None = None, fetcher: Callable[[], Fetcher] | None = None) -> list[Summary]:
    """Shops are read side by side, each one slowly; the results are saved one after another."""
    make = fetcher or (lambda: Fetcher(cfg.delay))
    with ThreadPoolExecutor(min(8, len(cfg.shops))) as pool:
        looks = list(pool.map(lambda s: look(s, make()), cfg.shops))
    now = at or datetime.now(timezone.utc)
    return [store.record(s.name, offers, now, seconds=sec, error=error, problems=problems) for s, (offers, problems, error, sec) in zip(cfg.shops, looks)]
