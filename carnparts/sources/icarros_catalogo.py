"""Catálogo 0 km do iCarros: preço sugerido (fabricante) e ficha técnica.

Navegação: /catalogo/marcas/{marca} -> /catalogo/marcas/{marca}/{modelo}
           -> <select class="versions-select"> com todas as versões do ano corrente
           -> /catalogo/marcas/{marca}/{modelo}/{versao}
Obs.: a seção de equipamentos da página é um bloco genérico (mesmos 28 itens marcados para
qualquer versão), por isso é ignorada; os equipamentos vêm dos anúncios (ver dataset.py).
"""
from __future__ import annotations

import html as htmllib
import logging
import re

from .. import db
from ..features import extract, fuel_from_text
from ..http import BlockedByRobots, PoliteSession
from ..text import body_for_model, canon_brand, parse_brl, parse_float, parse_int

log = logging.getLogger(__name__)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_version_page(h: str) -> dict:
    out: dict = {"specs": {}, "equipment": {}}
    m = re.search(r'price-label"[^>]*>\s*(R\$[^<]+)<', h)
    out["price"] = parse_brl(m.group(1)) if m else None
    t = re.search(r"<title>(.*?)</title>", h, re.S)
    out["title"] = _clean(t.group(1)) if t else None
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", h, re.S)
    out["h1"] = _clean(h1.group(1)) if h1 else None
    for sec in re.finditer(r'<div class="sheet-theme-container" id="([^"]+)">(.*?)(?=<div class="sheet-theme-container"|<footer)', h, re.S):
        sid, body = sec.group(1), sec.group(2)
        for it in re.findall(r'<div class="technical-sheet-item">(.*?)</div>', body, re.S):
            parts = [_clean(x) for x in re.findall(r"<(?:span|p)[^>]*>(.*?)</(?:span|p)>", it, re.S)]
            parts = [p for p in parts if p]
            if not parts:
                continue
            if sid.isupper():  # seções de equipamentos (SEGURANCA, CONFORTO, ...)
                present = "check_circle" in it
                out["equipment"][parts[0]] = present
            elif len(parts) >= 2:
                out["specs"][parts[0]] = parts[1]
    # ficha resumida (motor, câmbio, potência...) do topo da página
    for it in re.findall(r'<div class="technical-sheet-item">(.*?)</div>', h[: h.find("sheet-theme-container") if "sheet-theme-container" in h else len(h)], re.S):
        parts = [_clean(x) for x in re.findall(r"<(?:span|p)[^>]*>(.*?)</(?:span|p)>", it, re.S)]
        if len(parts) >= 2:
            out["specs"].setdefault(parts[0], parts[1])
    return out


def _spec(specs: dict, *names: str) -> str | None:
    for k, v in specs.items():
        if any(n.lower() in k.lower() for n in names):
            return v if v and v != "N/D" else None
    return None


def run(con, cfg: dict) -> dict:
    s = PoliteSession()
    base = cfg.get("base_url", "https://www.icarros.com.br")
    stats = {"versoes": 0, "modelos": 0, "erros": 0}
    for brand_slug in cfg.get("brands", []):
        try:
            h = s.get_text(f"{base}/catalogo/marcas/{brand_slug}")
        except BlockedByRobots:
            log.warning("robots.txt bloqueia %s", brand_slug)
            continue
        if not h:
            stats["erros"] += 1
            continue
        models = sorted(set(re.findall(rf'href="(?:{re.escape(base)})?/catalogo/marcas/{re.escape(brand_slug)}/([a-z0-9.\-]+)"', h)))
        for model_slug in models[: cfg.get("max_models_per_brand", 40)]:
            mh = s.get_text(f"{base}/catalogo/marcas/{brand_slug}/{model_slug}")
            if not mh:
                continue
            stats["modelos"] += 1
            sel = re.search(r'class="select versions-select"[^>]*>(.*?)</select>', mh, re.S)
            vers = re.findall(r'<option value="([^"]+)"', sel.group(1)) if sel else []
            vers += re.findall(rf'/catalogo/marcas/({re.escape(brand_slug)}/{re.escape(model_slug)}/[a-z0-9.\-]+)', mh)
            vers = list(dict.fromkeys(v for v in vers if v.count("/") == 2))
            for v in vers[: cfg.get("max_versions_per_model", 30)]:
                url = f"{base}/catalogo/marcas/{v}"
                vid = f"icarros:{v}"
                try:
                    vh = s.get_text(url)
                except BlockedByRobots:
                    continue
                if not vh:
                    stats["erros"] += 1
                    continue
                d = parse_version_page(vh)
                if not d.get("price"):
                    continue
                specs, equip = d["specs"], d["equipment"]
                version_slug = v.split("/")[-1]
                ym = re.search(r"-(\d{4})-(\d{4})$", version_slug)
                year_model = int(ym.group(2)) if ym else None
                brand = canon_brand(brand_slug.replace("-", " "))
                model = pretty_model(model_slug)
                version_name = re.sub(r"-(\d{4})-(\d{4})$", "", version_slug).replace("-", " ")
                # A lista de equipamentos do iCarros é um bloco genérico (mesmos itens marcados em
                # todas as versões), por isso NÃO é usada: atributos vêm do nome da versão e da ficha.
                feats = extract([version_name, d.get("h1"), _spec(specs, "Câmbio"), _spec(specs, "Tração"),
                                 _spec(specs, "Combustível")])
                fuel = fuel_from_text(_spec(specs, "Combustível"), version_name)
                db.upsert(con, "catalog_versions", [{
                    "id": vid, "source": "icarros", "brand": brand, "model": model,
                    "version": version_name, "year_model": year_model, "price": d["price"],
                    "fuel": fuel, "engine": _spec(specs, "Motor"),
                    "power_cv": parse_float((_spec(specs, "Potência") or "").split(":")[-1]),
                    "torque_kgfm": parse_float((_spec(specs, "Torque") or "").split(":")[-1]),
                    "transmission": _spec(specs, "Câmbio"), "traction": _spec(specs, "Tração"),
                    "body": body_for_model(model, version_name),
                    "specs_json": specs, "equipment_json": {"features": feats},
                    "url": url, "fetched_at": db.now()}])
                stats["versoes"] += 1
    stats.update(s.stats)
    return stats


def pretty_model(slug: str) -> str:
    """'polo-track' -> 'Polo Track' ; 't-cross' -> 'T-Cross' ; 'hb20s' -> 'HB20S' ; 'id.4' -> 'ID.4'"""
    parts = slug.split("-")
    joiner = "-" if len(parts[0]) == 1 or slug in ("hr-v", "cr-v", "zr-v", "wr-v", "e-tron") else " "
    out = []
    for p in parts:
        if re.search(r"\d", p) or len(p) <= 3:
            out.append(p.upper())
        else:
            out.append(p.capitalize())
    return joiner.join(out)


def doors(specs: dict) -> int | None:
    return parse_int(_spec(specs, "Portas"))
