"""A polite web client: obeys robots.txt, keeps a pause between requests, tries again when a shop stumbles."""
from __future__ import annotations

import logging
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

log = logging.getLogger(__name__)
AGENT = "shelfwatch/1.0"
LIMIT = 8 * 1024 * 1024


class FetchError(Exception):
    pass


@dataclass
class Page:
    url: str      # after redirects
    text: str


class Fetcher:
    def __init__(self, delay: float = 1.5, tries: int = 3, timeout: float = 20, sleep=time.sleep):
        self.delay, self.tries, self.timeout, self.sleep = delay, tries, timeout, sleep
        self._robots: dict[str, RobotFileParser] = {}
        self._last: dict[str, float] = {}

    def _wait(self, host: str) -> None:
        pause = self._last.get(host, float("-inf")) + self.delay - time.monotonic()
        if pause > 0:
            self.sleep(pause)
        self._last[host] = time.monotonic()

    def _open(self, url: str) -> Page:
        self._wait(urlsplit(url).netloc)
        req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "text/html,application/xhtml+xml", "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = r.read(LIMIT + 1)
            if len(body) > LIMIT:
                raise FetchError(f"{url}: larger than {LIMIT >> 20} MB")
            if r.headers.get("Content-Encoding") == "gzip":
                body = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, LIMIT * 4)
            return Page(r.url, body.decode(r.headers.get_content_charset() or "utf-8", errors="replace"))

    def allowed(self, url: str) -> bool:
        u = urlsplit(url)
        base = f"{u.scheme}://{u.netloc}"
        if base not in self._robots:
            rules = RobotFileParser()
            try:
                rules.parse(self._open(base + "/robots.txt").text.splitlines())
            except urllib.error.HTTPError as e:
                # no such file: everything is allowed; the shop is in trouble: leave it alone for now
                rules.parse([] if 400 <= e.code < 500 else ["User-agent: *", "Disallow: /"])
            except OSError as e:
                raise FetchError(f"{base}: {getattr(e, 'reason', e)}") from e
            wanted = rules.crawl_delay(AGENT)
            if wanted:
                self.delay = max(self.delay, min(float(wanted), 60))
            self._robots[base] = rules
        return self._robots[base].can_fetch(AGENT, url)

    def get(self, url: str) -> Page:
        if not self.allowed(url):
            raise FetchError(f"{url}: robots.txt does not allow it")
        for n in range(1, self.tries + 1):
            try:
                return self._open(url)
            except urllib.error.HTTPError as e:
                if e.code not in (429, 500, 502, 503, 504) or n == self.tries:
                    raise FetchError(f"{url}: the shop answered {e.code}") from e
                after = e.headers.get("Retry-After", "")
                pause = min(float(after), 120) if after.isdigit() else 2.0**n
            except (OSError, zlib.error) as e:  # includes timeouts and broken connections
                if n == self.tries:
                    raise FetchError(f"{url}: {getattr(e, 'reason', e)}") from e
                pause = 2.0**n
            log.info("%s: trouble, trying again in %.0f s", url, pause)
            self.sleep(pause)
        raise AssertionError("unreachable")
