"""Anúncios de veículos (novos e usados): Mercado Livre (API oficial), classificados (JSON-LD /
__NEXT_DATA__) e importação de CSV.

Tipo de vendedor (seller_type):
  concessionaria -> loja oficial / concessionária autorizada
  revendedor     -> loja multimarcas / revenda
  particular     -> pessoa física
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Iterator

from .. import config, db
from ..http import BlockedByRobots, PoliteSession
from ..text import canon_brand, parse_brl, parse_float, parse_int

log = logging.getLogger(__name__)

SELLER_ALIASES = {
    "concessionaria": ["concession", "oficial", "official", "autorizad", "dealer_official"],
    "revendedor": ["loja", "revend", "revenda", "dealer", "store", "multimarca", "pj", "profissional", "professional"],
    "particular": ["particular", "pessoa", "owner", "private", "pf", "individual"],
}


def seller_type(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).lower()
    for k, alist in SELLER_ALIASES.items():
        if any(a in s for a in alist):
            return k
    return None


def _listing_row(source: str, ext_id: str, **kw) -> dict:
    now = db.now()
    row = {"id": f"{source}:{ext_id}", "source": source, "first_seen": now, "last_seen": now}
    row.update({k: v for k, v in kw.items() if v is not None})
    if "brand" in row:
        row["brand"] = canon_brand(row["brand"])
    if row.get("year_model") is not None:
        row["year_model"] = parse_int(row["year_model"])
    if row.get("km") is not None:
        row["km"] = parse_float(str(row["km"]).replace(".", "")) if isinstance(row["km"], str) else row["km"]
    if row.get("price") is not None and not isinstance(row["price"], (int, float)):
        row["price"] = parse_brl(row["price"])
    if not row.get("condition"):
        row["condition"] = "novo" if (row.get("km") or 0) < 100 else "usado"
    return row


# =============================================================== Mercado Livre
def _meli_token(cfg: dict) -> str | None:
    """Usa MELI_ACCESS_TOKEN, ou renova via refresh token (MELI_CLIENT_ID/SECRET/REFRESH_TOKEN)."""
    token = os.environ.get(cfg.get("token_env", "MELI_ACCESS_TOKEN"))
    if token:
        return token
    cid, sec, ref = (os.environ.get(k) for k in ("MELI_CLIENT_ID", "MELI_CLIENT_SECRET", "MELI_REFRESH_TOKEN"))
    if not (cid and sec and ref):
        return None
    import requests
    r = requests.post("https://api.mercadolibre.com/oauth/token", timeout=30, data={
        "grant_type": "refresh_token", "client_id": cid, "client_secret": sec, "refresh_token": ref})
    if r.status_code != 200:
        log.warning("Mercado Livre: falha ao renovar token (HTTP %s)", r.status_code)
        return None
    data = r.json()
    if data.get("refresh_token") and data["refresh_token"] != ref:
        log.warning("Mercado Livre: o refresh token foi rotacionado; atualize o segredo MELI_REFRESH_TOKEN")
    return data.get("access_token")


def run_mercadolivre(con, cfg: dict) -> dict:
    token = _meli_token(cfg)
    if not token:
        return {"ignorado": "defina MELI_ACCESS_TOKEN ou MELI_CLIENT_ID/MELI_CLIENT_SECRET/MELI_REFRESH_TOKEN"}
    s = PoliteSession(min_interval_s=0.5, use_cache=False)
    headers = {"Authorization": f"Bearer {token}"}
    queries = cfg.get("queries") or [{"q": b} for b in config.sources()["fipe"]["brands"]]
    max_items, n = cfg.get("max_items", 4000), 0
    per_q = max(50, max_items // max(1, len(queries)))
    for q in queries:
        q = q if isinstance(q, dict) else {"q": q}
        for offset in range(0, min(per_q, 1000), 50):
            url = (f"https://api.mercadolibre.com/sites/MLB/search?category={cfg.get('category', 'MLB1744')}"
                   f"&q={q['q']}&offset={offset}&limit=50")
            r = s.get(url, headers=headers, check_robots=False)
            if r is None or r.status_code >= 400:
                log.warning("Mercado Livre HTTP %s", getattr(r, "status_code", None))
                break
            results = r.json().get("results", [])
            if not results:
                break
            rows = []
            for it in results:
                attrs = {a.get("id"): a.get("value_name") for a in it.get("attributes", [])}
                # atributos booleanos do anúncio (ex.: "Ar-condicionado: Sim") viram texto de equipamentos
                equip = [a.get("name") for a in it.get("attributes", []) if str(a.get("value_name")).lower() in ("sim", "yes")]
                seller = it.get("seller") or {}
                st = ("concessionaria" if it.get("official_store_id") else
                      "revendedor" if seller.get("car_dealer") or seller.get("seller_type") == "car_dealer" else
                      "particular")
                loc = it.get("location") or it.get("seller_address") or {}
                rows.append(_listing_row(
                    "mercadolivre", it["id"], url=it.get("permalink"), title=it.get("title"), description=", ".join(e for e in equip if e) or None,
                    brand=attrs.get("BRAND"), model=attrs.get("MODEL"), version=attrs.get("TRIM"),
                    year_model=attrs.get("VEHICLE_YEAR"), km=parse_float((attrs.get("KILOMETERS") or "").replace(".", "")),
                    price=it.get("price"), condition="novo" if it.get("condition") == "new" else "usado",
                    seller_type=st, fuel=attrs.get("FUEL_TYPE"), transmission=attrs.get("TRANSMISSION"),
                    color=attrs.get("COLOR"), city=(loc.get("city") or {}).get("name"),
                    state=(loc.get("state") or {}).get("name"), attrs_json=attrs))
            n += db.upsert(con, "listings", rows, keep_first=("first_seen",))
            if n >= max_items:
                return {"anuncios": n}
    return {"anuncios": n}


# ============================================================ classificados
def _walk(o: Any) -> Iterator[dict]:
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def _first(d: dict, *keys: str):
    for k in keys:
        for dk, v in d.items():
            if dk.lower() == k.lower() and v not in (None, "", [], {}):
                return v
    return None


def _name(v):
    if isinstance(v, dict):
        return v.get("name") or v.get("Name") or v.get("value") or v.get("label")
    return v


def extract_listings(html: str, source: str) -> list[dict]:
    """Extrai anúncios de uma página usando JSON-LD e __NEXT_DATA__/__NUXT__ (heurístico)."""
    blobs = []
    for m in re.finditer(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        try:
            blobs.append(json.loads(m.group(1)))
        except ValueError:
            pass
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if m:
        try:
            blobs.append(json.loads(m.group(1)))
        except ValueError:
            pass
    rows, seen = [], set()
    for blob in blobs:
        for d in _walk(blob):
            price = _first(d, "price", "salePrice", "Price", "preco", "valor")
            offers = d.get("offers") if isinstance(d.get("offers"), dict) else None
            if offers and not price:
                price = offers.get("price")
            brand = _name(_first(d, "brand", "make", "marca", "Make"))
            model = _name(_first(d, "model", "modelo", "Model"))
            if not (price and brand and model):
                continue
            price = parse_brl(price) if isinstance(price, str) else price
            if isinstance(price, dict):
                price = parse_brl(price.get("value") or price.get("amount"))
            if not isinstance(price, (int, float)) or not 5_000 < price < 10_000_000:
                continue
            ext = str(_first(d, "id", "uniqueId", "listingId", "sku", "url") or hash((brand, model, price)))
            if ext in seen:
                continue
            seen.add(ext)
            km = _first(d, "mileageFromOdometer", "km", "odometer", "quilometragem", "kilometers")
            km = _first(km, "value") if isinstance(km, dict) else km
            seller = _first(d, "seller", "sellerType", "seller_type", "tipoVendedor", "advertiserType")
            rows.append(_listing_row(
                source, ext, url=_first(d, "url", "link", "permalink"), title=_first(d, "name", "title", "titulo"),
                description=_first(d, "description", "descricao"), brand=str(brand), model=str(model),
                version=_name(_first(d, "version", "versao", "vehicleConfiguration", "trim")),
                year_model=_first(d, "modelDate", "vehicleModelDate", "yearModel", "anoModelo", "year"),
                km=parse_float(str(km).replace(".", "")) if km is not None else None, price=float(price),
                seller_type=seller_type(_first(seller, "@type", "type", "name") if isinstance(seller, dict) else seller),
                seller_name=_name(seller) if isinstance(seller, dict) else None,
                fuel=_name(_first(d, "fuelType", "combustivel")), transmission=_name(_first(d, "vehicleTransmission", "transmission", "cambio")),
                color=_name(_first(d, "color", "cor")), city=_first(d, "city", "cidade"), state=_first(d, "state", "estado", "uf"),
            ))
    return rows


def run_classificados(con, cfg: dict) -> dict:
    s = PoliteSession()
    stats: dict[str, Any] = {}
    for site in cfg.get("sites", []):
        if not site.get("enabled", True):
            continue
        n, status = 0, "ok"
        urls = []
        for u in site["start_urls"]:
            urls += [u.format(estado=e) for e in cfg.get("estados", ["sp"])] if "{estado}" in u else [u]
        for u in urls:
            for page in range(1, cfg.get("max_pages_per_site", 5) + 1):
                sep = "&" if "?" in u else "?"
                url = u if page == 1 else f"{u}{sep}{site.get('page_param', 'page')}={page}"
                try:
                    r = s.get(url)
                except BlockedByRobots:
                    status = "bloqueado por robots.txt"
                    break
                if r is None or r.status_code >= 400:
                    status = f"HTTP {getattr(r, 'status_code', 'erro')} (anti-robô?)"
                    break
                rows = extract_listings(r.text, site["name"])
                for row in rows:
                    if site.get("seller_hint") and not row.get("seller_type"):
                        row["seller_type"] = site["seller_hint"]
                if not rows:
                    break
                n += db.upsert(con, "listings", rows, keep_first=("first_seen",))
        stats[site["name"]] = {"anuncios": n, "status": status}
    return stats


# ================================================================ CSV import
CSV_COLUMNS = ["source", "id", "url", "title", "description", "brand", "model", "version", "year_model",
               "km", "price", "condition", "seller_type", "seller_name", "city", "state", "fuel", "transmission"]


def run_csv_import(con, cfg: dict) -> dict:
    folder = config.path(cfg.get("folder", "data/import"))
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in sorted(Path(folder).glob("*.csv")):
        with open(f, encoding="utf-8-sig") as fh:
            sample = fh.read(4096)
            fh.seek(0)
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            rows = []
            for i, r in enumerate(csv.DictReader(fh, dialect=dialect)):
                r = {k.strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in r.items() if k}
                if not r.get("price") or not r.get("brand"):
                    continue
                src = r.pop("source", None) or f.stem
                ext = r.pop("id", None) or r.get("url") or f"{f.stem}-{i}"
                r["seller_type"] = seller_type(r.get("seller_type")) or r.get("seller_type")
                r["km"] = parse_float(r["km"].replace(".", "")) if r.get("km") else None
                rows.append(_listing_row(src, ext, **{k: v for k, v in r.items() if k in CSV_COLUMNS and v != ""}))
            n += db.upsert(con, "listings", rows, keep_first=("first_seen",))
    return {"anuncios_importados": n}
