"""Utilitários de texto: normalização de marcas/modelos, preços em reais, números."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from . import config


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm(s: str | None) -> str:
    if not s:
        return ""
    s = strip_accents(str(s)).lower()
    s = re.sub(r"[^a-z0-9.+\- ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(s)).strip("-")


_PRICE_RE = re.compile(r"R\$\s*([0-9]{1,3}(?:[.\s][0-9]{3})+|[0-9]+)(?:,([0-9]{2}))?(\s*mil)?", re.I)


def parse_brl(s: str | float | int | None) -> float | None:
    """'R$ 146.832,00' -> 146832.0 ; 'R$ 99 mil' -> 99000.0"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = _PRICE_RE.search(str(s))
    if not m:
        digits = re.sub(r"[^0-9,]", "", str(s)).replace(",", ".")
        try:
            return float(digits) if digits else None
        except ValueError:
            return None
    val = float(re.sub(r"[.\s]", "", m.group(1)))
    if m.group(3):
        val *= 1000
    return val


def find_prices(text: str, lo: float = 15_000, hi: float = 5_000_000) -> list[tuple[float, int, int]]:
    """Encontra valores em R$ plausíveis para carros, com posição no texto."""
    out = []
    for m in _PRICE_RE.finditer(text):
        v = parse_brl(m.group(0))
        if v and lo <= v <= hi:
            out.append((v, m.start(), m.end()))
    return out


def parse_int(s) -> int | None:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s)
    d = re.sub(r"[^0-9]", "", str(s))
    return int(d) if d else None


def parse_float(s) -> float | None:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(s))
    return float(m.group(0).replace(",", ".")) if m else None


# ------------------------------------------------------------------ marcas
@lru_cache(maxsize=None)
def _brand_alias() -> dict[str, str]:
    out = {}
    for canon, aliases in config.brands()["brands"].items():
        out[norm(canon)] = canon
        for a in aliases:
            out[norm(a)] = canon
    return out


def canon_brand(s: str | None) -> str | None:
    if not s:
        return None
    n = norm(s)
    alias = _brand_alias()
    if n in alias:
        return alias[n]
    # "VW - VolksWagen", "GM - Chevrolet"
    for part in re.split(r"\s*[-/]\s*", n):
        if part in alias:
            return alias[part]
    for k in sorted(alias, key=len, reverse=True):
        if n.startswith(k + " ") or n == k:
            return alias[k]
    return s.strip().title()


def is_premium(brand: str | None) -> bool:
    return brand in set(config.brands().get("premium", []))


@lru_cache(maxsize=None)
def _body_map() -> list[tuple[str, str]]:
    pairs = []
    for body, models in config.brands()["carroceria"].items():
        for m in models:
            pairs.append((norm(str(m)), body))
    return sorted(pairs, key=lambda p: len(p[0]), reverse=True)


def body_for_model(model: str | None, version: str | None = None) -> str | None:
    text = norm(f"{model or ''} {version or ''}")
    if not text:
        return None
    for name, body in _body_map():
        if re.search(rf"(^|\s){re.escape(name)}($|\s)", text):
            return body
    return None


def model_key(model_name: str | None) -> str:
    """Chave curta do modelo a partir de um nome FIPE/anúncio: 'POLO Track 1.0 Flex' -> 'polo track'."""
    n = norm(model_name)
    toks = []
    for t in n.split():
        if re.match(r"^\d+\.\d", t) or t in {"flex", "gasolina", "diesel", "aut", "mec", "16v", "8v", "12v"}:
            break
        toks.append(t)
        if len(toks) == 3:
            break
    return " ".join(toks)
