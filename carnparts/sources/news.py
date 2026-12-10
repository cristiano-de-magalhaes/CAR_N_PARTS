"""Notícias automotivas (RSS) e tabelas de preço de referência (Quatro Rodas, Autoesporte, ...).

* Notícias: cada artigo do feed é baixado e as frases com "R$" são associadas ao
  modelo citado -> tabela news_mentions (preço "de mídia" por modelo, com data).
* Referências: tabelas HTML (<table>) em artigos de preço; cada linha com modelo/versão,
  ano (opcional) e preço vira um registro em reference_prices com o rótulo da fonte.
"""
from __future__ import annotations

import hashlib
import html as htmllib
import logging
import re
from datetime import datetime

import feedparser

from .. import db
from ..http import BlockedByRobots, PoliteSession
from ..matching import ModelIndex, mentions_with_prices
from ..text import norm, parse_brl

log = logging.getLogger(__name__)


def _text(h: str) -> str:
    h = re.sub(r"<(script|style|noscript|svg|nav|footer|header|aside)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
    body = re.search(r"<article[^>]*>(.*?)</article>", h, re.S | re.I)
    h = body.group(1) if body else h
    paras = re.findall(r"<(?:p|li|h[1-4]|td)[^>]*>(.*?)</(?:p|li|h[1-4]|td)>", h, re.S | re.I)
    return "\n".join(re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", p))).strip() for p in paras)


def _date(entry) -> str | None:
    for k in ("published_parsed", "updated_parsed"):
        if entry.get(k):
            return datetime(*entry[k][:6]).isoformat()
    return None


def _feed(s: PoliteSession, url: str):
    txt = s.get_text(url, check_robots=False)  # feeds RSS são feitos para consumo automatizado
    return feedparser.parse(txt or "")


def run_news(con, cfg: dict) -> dict:
    s = PoliteSession()
    idx = ModelIndex.from_db(con)
    stats = {}
    for f in cfg.get("feeds", []):
        feed = _feed(s, f["url"])
        n_art = n_men = 0
        for e in feed.entries[: cfg.get("max_articles_per_feed", 40)]:
            url = e.get("link")
            if not url:
                continue
            pub = _date(e)
            summary = re.sub(r"<[^>]+>", " ", e.get("summary", ""))
            db.upsert(con, "news_articles", [{"url": url, "source": f["name"], "label": f["label"],
                                              "title": e.get("title"), "published_at": pub,
                                              "summary": summary[:1000], "fetched_at": db.now()}])
            n_art += 1
            text = f"{e.get('title', '')}.\n{summary}"
            if cfg.get("fetch_articles", True):
                try:
                    h = s.get_text(url)
                    if h:
                        text += "\n" + _text(h)
                except BlockedByRobots:
                    pass
            rows = []
            for m in mentions_with_prices(text, idx):
                mid = hashlib.sha1(f"{url}|{m['model']}|{m['price']}".encode()).hexdigest()[:16]
                rows.append({"id": mid, "url": url, "source": f["name"], "published_at": pub, **m})
            n_men += db.upsert(con, "news_mentions", rows)
        stats[f["name"]] = {"artigos": n_art, "mencoes_preco": n_men}
    return stats


# ======================================================= tabelas de referência
def parse_tables(h: str, idx: ModelIndex) -> list[dict]:
    out = []
    for tbl in re.findall(r"<table[^>]*>(.*?)</table>", h, re.S | re.I):
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S | re.I):
            cells = [re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                     for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
            if len(cells) < 2:
                continue
            price_cells = [c for c in cells if "R$" in c]
            if not price_cells:
                continue
            label = " ".join(c for c in cells if "R$" not in c)
            hits = idx.find(norm(label))
            if not hits:
                continue
            _, _, brand, model = hits[0]
            year = re.search(r"\b(20[0-3]\d)\b", label)
            price = parse_brl(price_cells[0])
            if price and 15_000 < price < 5_000_000:
                out.append({"brand": brand, "model": model, "version": label[:200],
                            "year_model": int(year.group(1)) if year else None, "price": price,
                            "context": " | ".join(cells)[:400]})
    return out


def run_references(con, cfg: dict) -> dict:
    s = PoliteSession()
    idx = ModelIndex.from_db(con)
    stats = {}
    for t in cfg.get("tabelas", []):
        if not t.get("enabled", True):
            stats[t["name"]] = "desabilitada"
            continue
        urls = list(t.get("urls", []))
        if t.get("discover_feed"):
            feed = _feed(s, t["discover_feed"])
            kws = [k.lower() for k in t.get("discover_keywords", [])]
            for e in feed.entries:
                blob = f"{e.get('title', '')} {e.get('summary', '')}".lower()
                if any(k in blob for k in kws):
                    urls.append((e.get("link"), _date(e)))
        n = 0
        for u in urls:
            url, pub = (u if isinstance(u, tuple) else (u, None))
            try:
                h = s.get_text(url)
            except BlockedByRobots:
                continue
            if not h:
                continue
            rows = parse_tables(h, idx)
            # artigos sem <table>: usa frases "Modelo ... R$ xxx" como referência da publicação
            if not rows:
                rows = [dict(m, version=None) for m in mentions_with_prices(_text(h), idx)]
            for r in rows:
                r.update({"id": hashlib.sha1(f"{t['name']}|{url}|{r['model']}|{r.get('version')}|{r['price']}".encode()).hexdigest()[:16],
                          "source": t["name"], "label": t["label"], "url": url,
                          "published_at": pub, "fetched_at": db.now()})
            n += db.upsert(con, "reference_prices", rows)
        stats[t["name"]] = {"urls": len(urls), "precos": n}
    return stats
