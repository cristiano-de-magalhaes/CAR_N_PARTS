"""Anúncios reais de marketplaces brasileiros que publicam dados estruturados nas páginas de busca.

Cada site é lido só por caminhos permitidos no robots.txt, com User-Agent identificado, intervalo
mínimo entre requisições e cache em disco (ver carnparts/http.py):

  napista       https://napista.com.br/busca/{marca}-{modelo}[/{ano}]        (__NEXT_DATA__, 48 por página)
  mobiauto      https://www.mobiauto.com.br/comprar/carros/brasil/{marca}/{modelo}[/pagina-N]
                                                                               (__NEXT_DATA__, 24 por página)
  chavesnamao   https://www.chavesnamao.com.br/carros/brasil/{marca}-{modelo}/  (JSON-LD ItemList, 30 por página)

A lista de modelos vem do catálogo 0 km já coletado (mesmos modelos que a FIPE) mais `modelos_extra`
(modelos fora de linha muito comuns no mercado de usados). Os três sites rodam em paralelo (um host
por thread; o intervalo mínimo vale por host).

Tipo de vendedor (heurística documentada no README):
  concessionaria -> nome da loja contém "concession"/"autorizad"/"oficial" ou a própria marca do carro
  revendedor     -> loja identificada pelo site (código de parceiro, Organization) ou nome comercial
                    (veículos, multimarcas, motors...) ou o mesmo vendedor com 3+ anúncios na coleta
  particular     -> demais (nome de pessoa física)
"""
from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .. import db
from ..http import BlockedByRobots, PoliteSession
from ..text import norm, slug
from .listings import _listing_row

log = logging.getLogger(__name__)

NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
LD_RE = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
STORE_WORDS = re.compile(r"\b(ve[ií]culos?|multimarcas?|motors?|automoveis|autom[oó]veis|auto|autos|car|cars|"
                         r"seminovos|ltda|me|eireli|com[eé]rcio|garage|garagem|store|stock|premium|import|mult)\b", re.I)
DEALER_WORDS = re.compile(r"concession|autorizad|\boficial\b", re.I)


def classify_seller(name: str | None, brand: str | None, store: bool | None) -> str:
    n = norm(name or "")
    b = norm(brand or "").split(" ")[-1]  # "caoa chery" -> "chery"
    if n and (DEALER_WORDS.search(n) or (b and len(b) > 2 and re.search(rf"\b{re.escape(b)}\b", n))):
        return "concessionaria"
    if store or (name and STORE_WORDS.search(n)):
        return "revendedor"
    return "particular"


def _next_data(html: str) -> dict | None:
    m = NEXT_RE.search(html or "")
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


# ===================================================================== NaPista
def parse_napista(html: str, page_url: str) -> list[dict]:
    d = _next_data(html)
    sr = ((d or {}).get("props", {}).get("pageProps", {}) or {}).get("searchResult") or {}
    rows = []
    for o in sr.get("offers") or []:
        if not o.get("price") or not o.get("id"):
            continue
        loc = o.get("location") or {}
        equip = [str(x.get("name") if isinstance(x, dict) else x) for x in (o.get("equipments") or []) + (o.get("features") or [])]
        brand = o.get("makeName")
        rows.append(_listing_row(
            "napista", o["id"], url=page_url, title=o.get("versionName"), brand=brand,
            model=(o.get("modelName") or "").title() or None, version=o.get("versionName"),
            year_model=o.get("modelYear"), year_fab=o.get("manufacturedYear"), km=o.get("mileage"),
            price=float(o["price"]), condition="novo" if o.get("newVehicle") and (o.get("mileage") or 0) < 1000 else None,
            seller_name=o.get("seller"), city=loc.get("city"), state=loc.get("uf"),
            seller_type=classify_seller(o.get("seller"), brand, bool(o.get("sellerCommercialPartnerCode"))),
            description="; ".join(equip) or None,
        ))
    return rows


def _napista_urls(brand: str, model: str, cfg: dict) -> list[str]:
    base = f"https://napista.com.br/busca/{slug(brand)}-{slug(model)}"
    return [base] + [f"{base}/{y}" for y in cfg.get("anos", [])]


# ==================================================================== Mobiauto
def parse_mobiauto(html: str, page_url: str) -> list[dict]:
    d = _next_data(html)
    deals = ((d or {}).get("props", {}).get("pageProps", {}) or {}).get("deals") or {}
    rows = []
    for o in deals.get("results") or []:
        t = o.get("trim") or {}
        if not o.get("price") or not o.get("id"):
            continue
        brand = (t.get("make") or {}).get("name")
        dealer = o.get("dealer") or {}
        loc = dealer.get("location") or {}
        rows.append(_listing_row(
            "mobiauto", str(o["id"]), url=page_url,
            title=" ".join(x for x in (brand, (t.get("model") or {}).get("name"), t.get("name")) if x),
            brand=brand, model=(t.get("model") or {}).get("name"), version=t.get("name"),
            year_model=(t.get("model") or {}).get("year"), year_fab=t.get("productionYear"), km=o.get("km"),
            price=float(o["price"]), condition="novo" if o.get("deal0km") and (o.get("km") or 0) < 1000 else None,
            seller_name=dealer.get("name"), city=loc.get("city"), state=loc.get("state"),
            seller_type="concessionaria" if o.get("oem") else classify_seller(dealer.get("name"), brand, None),
            fuel=(t.get("fuel") or {}).get("name"), transmission=(t.get("transmission") or {}).get("name"),
            body=None,
        ))
    return rows


def _mobiauto_urls(brand: str, model: str, cfg: dict) -> list[str]:
    base = f"https://www.mobiauto.com.br/comprar/carros/brasil/{slug(brand)}/{slug(model)}"
    return [base] + [f"{base}/pagina-{p}" for p in range(2, cfg.get("paginas", 2) + 1)]


# ================================================================ Chaves na Mão
def parse_chavesnamao(html: str, page_url: str) -> list[dict]:
    rows = []
    for m in LD_RE.finditer(html or ""):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        if not (isinstance(d, dict) and d.get("@type") == "ItemList"):
            continue
        for el in d.get("itemListElement") or []:
            it = (el or {}).get("item") or {}
            off = it.get("offers") or {}
            url = it.get("url") or ""
            mid = re.search(r"/id-(\d+)", url)
            if not mid or not off.get("price"):
                continue
            brand = (it.get("brand") or {}).get("name") if isinstance(it.get("brand"), dict) else it.get("brand")
            seller = off.get("seller") or {}
            name = it.get("name") or ""
            # "FIAT TORO 2027 1.3 T270 FREEDOM 4X2 4P" -> versão = o que vem depois do ano
            ver = re.split(r"\b(19|20)\d{2}\b", name, maxsplit=1)
            version = ver[-1].strip() if len(ver) > 1 else name
            odo = it.get("mileageFromOdometer") or {}
            rows.append(_listing_row(
                "chavesnamao", mid.group(1), url=url, title=name, brand=(brand or "").title() or None,
                model=(it.get("model") or "").title() or None, version=version or None,
                year_model=it.get("vehicleModelDate"), km=odo.get("value") if isinstance(odo, dict) else None,
                price=float(off["price"]),
                condition="novo" if "NewCondition" in str(it.get("itemCondition")) else None,
                seller_name=seller.get("name"),
                seller_type=classify_seller(seller.get("name"), brand, seller.get("@type") == "Organization"),
                fuel=it.get("fuelType"), transmission=it.get("vehicleTransmission"), color=it.get("color"),
                state=(re.search(r"/carro/([a-z]{2})-", url).group(1).upper() if re.search(r"/carro/([a-z]{2})-", url) else None),
            ))
    return rows


def _chavesnamao_urls(brand: str, model: str, cfg: dict) -> list[str]:
    return [f"https://www.chavesnamao.com.br/carros/brasil/{slug(brand)}-{slug(model)}/"]


SITES: dict[str, tuple[Callable, Callable]] = {
    "napista": (_napista_urls, parse_napista),
    "mobiauto": (_mobiauto_urls, parse_mobiauto),
    "chavesnamao": (_chavesnamao_urls, parse_chavesnamao),
}


# ================================================================== execução
def search_models(con, cfg: dict) -> list[tuple[str, str]]:
    """(marca, modelo-base) únicos: catálogo 0 km + extras; 'S10 Cabine Dupla' e 'S10 Cabine Simples' -> 'S10'."""
    seen, out = set(), []
    cat = con.execute("SELECT DISTINCT brand, model FROM catalog_versions WHERE model IS NOT NULL").fetchall()
    pairs = [(r[0], r[1]) for r in cat] + [tuple(x.split("|", 1)) for x in cfg.get("modelos_extra", [])]
    drop = re.compile(r"\b(cabine (dupla|simples)|chassi|plug in|hybrid|hibrido|ev|e tron|sedan|hatchback|avant|"
                      r"sportback|cabrio|gran coupe|max drive|pro|plus|sport|premium|furgao|van)\b.*$", re.I)
    for brand, model in pairs:
        base = drop.sub("", model).strip() or model
        for m in (model, base):
            key = (slug(brand), slug(m))
            if key not in seen:
                seen.add(key)
                out.append((brand, m))
    return out[: cfg.get("max_modelos", 10_000)]


def _crawl_site(name: str, models: list[tuple[str, str]], cfg: dict) -> tuple[list[dict], dict]:
    urls_fn, parse = SITES[name]
    s = PoliteSession(min_interval_s=cfg.get("min_interval_s"))
    rows: list[dict] = []
    st = {"paginas": 0, "vazias": 0, "erros": 0, "status": "ok"}
    for brand, model in models:
        for url in urls_fn(brand, model, cfg):
            try:
                r = s.get(url)
            except BlockedByRobots:
                st["status"] = "bloqueado por robots.txt"
                return rows, st
            except Exception as exc:  # rede
                st["erros"] += 1
                log.debug("%s %s: %r", name, url, exc)
                break
            if r is None or r.status_code >= 400:
                st["erros"] += 1
                if r is not None and r.status_code in (403, 429):
                    st["status"] = f"HTTP {r.status_code} (anti-robô); parei"
                    return rows, st
                break
            st["paginas"] += 1
            got = parse(r.text, str(r.url))
            # redirecionou para uma busca genérica (slug de modelo não existe no site): descarta
            wb = slug(brand).split("-")[-1]
            wm = slug(model).split("-")[0]
            got = [g for g in got if wb in slug(g.get("brand") or "")
                   and wm.replace("-", "") in slug(f'{g.get("model") or ""} {g.get("title") or ""}').replace("-", "")]
            if not got:
                st["vazias"] += 1
                break
            rows += got
    log.info("%s: %d anúncios em %d páginas", name, len(rows), st["paginas"])
    return rows, st


def run(con, cfg: dict) -> dict:
    models = search_models(con, cfg)
    sites = [n for n, c in cfg.get("sites", {}).items() if c.get("enabled", True) and n in SITES]
    log.info("marketplaces: %d buscas de modelo em %s", len(models), ", ".join(sites))
    stats: dict[str, Any] = {"modelos": len(models)}
    with ThreadPoolExecutor(max_workers=len(sites) or 1) as ex:
        futs = {n: ex.submit(_crawl_site, n, models, {**cfg, **cfg["sites"][n]}) for n in sites}
        for n, f in futs.items():
            rows, st = f.result()
            st["anuncios"] = db.upsert(con, "listings", rows, keep_first=("first_seen",))
            # o mesmo vendedor com vários anúncios é loja, não pessoa física
            con.execute("""UPDATE listings SET seller_type='revendedor' WHERE source=? AND seller_type='particular'
                           AND seller_name IN (SELECT seller_name FROM listings WHERE source=? AND seller_name IS NOT NULL
                                               GROUP BY seller_name HAVING COUNT(*) >= 3)""", (n, n))
            con.commit()
            stats[n] = st
    if cfg.get("sites", {}).get("chavesnamao", {}).get("enabled", True):
        stats["opcionais"] = run_details(con, {**cfg, **cfg["sites"]["chavesnamao"]})
    return stats


# ======================================================= opcionais (detalhe)
def parse_chavesnamao_optionals(html: str) -> list[str]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "lxml")
    items: list[str] = []
    for ul in soup.select("ul[id^=vehicle-optionals]"):
        items += [li.get_text(" ", strip=True) for li in ul.find_all("li")]
    return [i for i in dict.fromkeys(items) if i]


def run_details(con, cfg: dict) -> dict:
    """Lista de opcionais da página do anúncio (Chaves na Mão; caminho /carro/... liberado no robots.txt).

    Amostra intercalada entre modelos (round-robin), até `max_detalhes` por execução, só para anúncios
    ainda sem opcionais. Os demais anúncios recebem a prevalência observada por modelo/acabamento
    (imputação em dataset.py)."""
    n_max = int(cfg.get("max_detalhes", 0))
    if n_max <= 0:
        return {"detalhes": 0}
    todo = con.execute("""
        SELECT id, url FROM (
            SELECT id, url, ROW_NUMBER() OVER (PARTITION BY brand, model ORDER BY year_model DESC, id) AS rn
            FROM listings WHERE source='chavesnamao' AND url LIKE 'https://www.chavesnamao.com.br/carro/%'
                  AND (description IS NULL OR description = ''))
        ORDER BY rn, id LIMIT ?""", (n_max,)).fetchall()
    s = PoliteSession(min_interval_s=cfg.get("min_interval_s"))
    st = {"paginas": 0, "com_opcionais": 0, "erros": 0, "status": "ok"}
    for i, (lid, url) in enumerate(todo, 1):
        try:
            r = s.get(url)
        except BlockedByRobots:
            st["status"] = "bloqueado por robots.txt"
            break
        except Exception:
            st["erros"] += 1
            continue
        if r is None or r.status_code >= 400:
            st["erros"] += 1
            if r is not None and r.status_code in (403, 429):
                st["status"] = f"HTTP {r.status_code}; parei"
                break
            continue
        st["paginas"] += 1
        items = parse_chavesnamao_optionals(r.text)
        # "-" marca "visitado, sem opcionais" para não buscar de novo
        con.execute("UPDATE listings SET description=? WHERE id=?", ("Opcionais: " + "; ".join(items) if items else "-", lid))
        con.commit()  # transação curta: não bloqueia outras etapas gravando no mesmo banco
        st["com_opcionais"] += bool(items)
        if i % 100 == 0:
            log.info("opcionais: %d/%d páginas", i, len(todo))
    con.commit()
    return st
