"""Extração de atributos (features) a partir de texto livre e listas de equipamentos."""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable

from . import config
from .text import strip_accents


@lru_cache(maxsize=None)
def _compiled() -> dict[str, list[re.Pattern]]:
    out = {}
    for key, spec in config.features()["binary"].items():
        out[key] = [re.compile(strip_accents(p), re.I) for p in spec.get("patterns", [])]
    return out


@lru_cache(maxsize=None)
def _cat_compiled() -> dict[str, dict[str, list[re.Pattern]]]:
    out = {}
    for var, spec in config.features().get("categorical", {}).items():
        out[var] = {val: [re.compile(strip_accents(p), re.I) for p in pats]
                    for val, pats in spec["values"].items()}
    return out


def binary_keys() -> list[str]:
    return list(config.features()["binary"].keys())


def numeric_keys() -> list[str]:
    return list(config.features()["numeric"].keys())


def feature_meta() -> dict[str, dict]:
    f = config.features()
    meta = {}
    for k, v in f["numeric"].items():
        meta[k] = {"label": v["label"], "group": v["group"], "sign": v["sign"], "kind": "numeric",
                   "unit": v.get("unit")}
    for k, v in f["binary"].items():
        meta[k] = {"label": v["label"], "group": v["group"], "sign": v["sign"], "kind": "binary"}
    return meta


def extract(texts: Iterable[str | None]) -> dict[str, int]:
    """Retorna {feature: 1} para cada atributo encontrado em qualquer um dos textos."""
    blob = strip_accents(" | ".join(t for t in texts if isinstance(t, str) and t)).lower()
    found = {}
    for key, pats in _compiled().items():
        if any(p.search(blob) for p in pats):
            found[key] = 1
    # "ar-condicionado digital" implica ar-condicionado
    if found.get("ar_digital"):
        found["ar_condicionado"] = 1
    if found.get("adas") and re.search(r"piloto autom[aá]tico adaptativo|\bacc\b", blob):
        found["piloto_automatico"] = 1
    if found.get("carplay"):
        found["multimidia"] = 1
    # "vidros elétricos" etc. não devem marcar carro elétrico
    if found.get("eletrico") and not re.search(r"100% eletric|\bbev\b|kwh|motor eletrico", blob):
        found.pop("eletrico")
    return found


def categorical(var: str, texts: Iterable[str | None]) -> str | None:
    blob = strip_accents(" | ".join(t for t in texts if isinstance(t, str) and t)).lower()
    for val, pats in _cat_compiled()[var].items():
        if any(p.search(blob) for p in pats):
            return val
    return None


def fuel_from_text(*texts: str | None) -> str | None:
    blob = strip_accents(" ".join(t for t in texts if isinstance(t, str) and t)).lower()
    if re.search(r"100% eletric|\bbev\b|\d+ ?kwh|\beletrico\b", blob):
        return "eletrico"
    if re.search(r"hibrid|hybrid|\bhev\b|phev|mhev", blob):
        return "hibrido"
    if re.search(r"diesel|\btdi\b|\bdie\b|\bdies\b|crdi", blob):
        return "diesel"
    if re.search(r"\bflex\b|alcool/gasolina|alcool e gasolina", blob):
        return "flex"
    if re.search(r"gasolina", blob):
        return "gasolina"
    return None


def engine_liters(*texts: str | None) -> float | None:
    blob = " ".join(t for t in texts if isinstance(t, str) and t)
    m = re.search(r"\b([0-6][.,]\d)\b", blob)
    if m:
        v = float(m.group(1).replace(",", "."))
        if 0.8 <= v <= 6.8:
            return v
    return None
