"""Cliente HTTP "educado": robots.txt, limite de taxa por domínio, retries e cache em disco."""
from __future__ import annotations

import hashlib
import json
import logging
import time
import urllib.robotparser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from . import config

log = logging.getLogger(__name__)


class BlockedByRobots(Exception):
    pass


class PoliteSession:
    def __init__(self, min_interval_s: float | None = None, use_cache: bool = True):
        cfg = config.sources()["http"]
        self.cfg = cfg
        self.min_interval = min_interval_s if min_interval_s is not None else cfg["min_interval_s"]
        self.timeout = cfg["timeout_s"]
        self.max_retries = cfg["max_retries"]
        self.respect_robots = cfg.get("respect_robots", True)
        self.use_cache = use_cache
        self.cache_dir = config.path(cfg["cache_dir"])
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_ttl = cfg.get("cache_ttl_hours", 20) * 3600
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": cfg["user_agent"],
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.6",
        })
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.stats = {"requests": 0, "cache_hits": 0, "errors": 0, "blocked": 0}

    # ------------------------------------------------------------------ robots
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.s.get(base + "/robots.txt", timeout=self.timeout)
                if r.status_code >= 400:
                    rp = None  # sem robots.txt => permitido
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(self.s.headers["User-Agent"], url)

    # -------------------------------------------------------------- throttling
    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        wait = self._last.get(host, 0) + self.min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.monotonic()

    def _cache_path(self, method: str, url: str, data: Any) -> Path:
        key = hashlib.sha1(f"{method} {url} {json.dumps(data, sort_keys=True, default=str)}".encode()).hexdigest()
        return self.cache_dir / key[:2] / f"{key}.cache"

    # ----------------------------------------------------------------- request
    def request(self, method: str, url: str, *, data: Any = None, headers: dict | None = None,
                cache: bool | None = None, check_robots: bool = True) -> requests.Response | None:
        use_cache = self.use_cache if cache is None else cache
        cp = self._cache_path(method, url, data)
        if use_cache and cp.exists() and time.time() - cp.stat().st_mtime < self.cache_ttl:
            self.stats["cache_hits"] += 1
            resp = requests.Response()
            resp.status_code = 200
            resp._content = cp.read_bytes()
            resp.url = url
            resp.encoding = "utf-8"
            return resp
        if check_robots and not self.allowed(url):
            self.stats["blocked"] += 1
            raise BlockedByRobots(url)
        for attempt in range(1, self.max_retries + 1):
            self._throttle(url)
            try:
                self.stats["requests"] += 1
                r = self.s.request(method, url, data=data, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                log.warning("erro %s em %s (tentativa %d)", exc, url, attempt)
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(60, 3 * 2 ** attempt))
                continue
            if r.status_code >= 400:
                self.stats["errors"] += 1
                log.info("HTTP %s em %s", r.status_code, url)
                return r
            if use_cache:
                cp.parent.mkdir(parents=True, exist_ok=True)
                cp.write_bytes(r.content)
            return r
        self.stats["errors"] += 1
        return None

    def get(self, url: str, **kw) -> requests.Response | None:
        return self.request("GET", url, **kw)

    def post(self, url: str, data: Any = None, **kw) -> requests.Response | None:
        return self.request("POST", url, data=data, **kw)

    def get_text(self, url: str, **kw) -> str | None:
        r = self.get(url, **kw)
        if r is None or r.status_code >= 400:
            return None
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        return r.text

    def get_json(self, url: str, **kw) -> Any:
        r = self.get(url, **kw)
        if r is None or r.status_code >= 400:
            return None
        try:
            return r.json()
        except ValueError:
            return None
