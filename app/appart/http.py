"""Polite HTTP client: one request at a time, a fixed pause per host, no redirect following,
no cookies kept between runs, and a hard stop when a site answers with a challenge.

Nothing personal is ever sent: only the generic User-Agent and Accept headers below.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import requests

log = logging.getLogger("appart.http")

# Vendor challenge pages (DataDome, Cloudflare): never worked around, the source is stopped for the run.
CHALLENGE_MARKERS = ("captcha-delivery.com", "cf-chl-", "/cdn-cgi/challenge-platform", "px-captcha")


class SourceBlocked(Exception):
    """The site answered with a captcha / 403 / 429 challenge: stop this source for the run."""


class FetchError(Exception):
    """Network error or unexpected answer for one request."""


@dataclass
class Response:
    url: str
    status: int
    headers: dict
    text: str

    @property
    def location(self) -> str | None:
        return self.headers.get("location")

    def json(self):
        return json.loads(self.text)


def looks_like_challenge(status: int, headers: dict, text: str) -> bool:
    if status in (403, 429):
        return True
    return len(text) < 50000 and any(m in text[:20000] for m in CHALLENGE_MARKERS)


@dataclass
class PoliteClient:
    user_agent: str
    delay: float = 1.5
    timeout: float = 30.0
    save_dir: Path | None = None      # when set, every answer is also written there (debug / fixtures)
    requests_made: int = 0
    _last: dict = field(default_factory=dict)
    _session: requests.Session | None = None

    def _sess(self) -> requests.Session:
        if self._session is None:
            s = requests.Session()
            s.headers.clear()
            s.headers.update({"User-Agent": self.user_agent, "Accept-Language": "fr-FR,fr;q=0.9",
                              "Accept-Encoding": "gzip, deflate"})
            self._session = s
        return self._session

    def get(self, url: str, params: dict | None = None, accept: str = "text/html,application/xhtml+xml,*/*;q=0.8",
            retries: int = 0, headers: dict | None = None) -> Response:
        """`headers`: extra request headers (the Jinka bearer token); never logged nor saved."""
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        host = urlsplit(url).netloc
        attempt = 0
        while True:
            wait = self.delay - (time.monotonic() - self._last.get(host, -1e9))
            if wait > 0:
                time.sleep(wait)
            self.requests_made += 1
            try:
                r = self._sess().get(url, timeout=self.timeout, allow_redirects=False,
                                     headers={"Accept": accept, **(headers or {})})
            except requests.RequestException as e:
                self._last[host] = time.monotonic()
                if attempt < retries:
                    attempt += 1
                    log.warning("network error on %s (%s), one retry", url, type(e).__name__)
                    time.sleep(5)
                    continue
                raise FetchError(f"{type(e).__name__}: {e}") from e
            self._last[host] = time.monotonic()
            headers = {k.lower(): v for k, v in r.headers.items()}
            text = r.content.decode("utf-8", "replace")   # pages are UTF-8 with a few stray bytes
            resp = Response(url=url, status=r.status_code, headers=headers, text=text)
            self._save(resp)
            if looks_like_challenge(resp.status, headers, text):
                raise SourceBlocked(f"HTTP {resp.status} challenge on {host}")
            if resp.status >= 500 and attempt < retries:
                attempt += 1
                log.warning("HTTP %s on %s, one retry", resp.status, url)
                time.sleep(5)
                continue
            log.debug("GET %s -> %s (%d bytes)", url, resp.status, len(text))
            return resp

    def _save(self, resp: Response) -> None:
        if not self.save_dir:
            return
        self.save_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha1(resp.url.encode()).hexdigest()[:16]
        (self.save_dir / f"{key}.json").write_text(json.dumps(
            {"url": resp.url, "status": resp.status, "location": resp.location, "text": resp.text},
            ensure_ascii=False), encoding="utf-8")


class ReplayClient:
    """Offline stand-in for PoliteClient, fed from a directory written with save_dir (tests, debugging)."""

    def __init__(self, directory: Path):
        self.pages = {}
        for f in Path(directory).glob("*.json"):
            d = json.loads(f.read_text(encoding="utf-8"))
            self.pages[d["url"]] = d
        self.requests_made = 0

    def get(self, url, params=None, accept=None, retries=0, headers=None) -> Response:
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        self.requests_made += 1
        d = self.pages.get(url)
        if d is None:
            raise FetchError(f"not in replay set: {url}")
        return Response(url=url, status=d["status"], headers={"location": d["location"]} if d.get("location") else {},
                        text=d["text"])
