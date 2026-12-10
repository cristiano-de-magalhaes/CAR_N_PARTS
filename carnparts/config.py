"""Carregamento de configuração (YAML) e caminhos do projeto."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
SITE_DIR = ROOT / "docs"
SITE_DATA_DIR = SITE_DIR / "data"


def _load(name: str) -> dict[str, Any]:
    with open(CONFIG_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@lru_cache(maxsize=None)
def sources() -> dict[str, Any]:
    cfg = _load("sources.yaml")
    contact = os.environ.get("CARNPARTS_CONTACT")
    if contact:
        cfg["http"]["user_agent"] = f"CarNPartsBot/1.0 (+{contact}; pesquisa de precos)"
    return cfg


@lru_cache(maxsize=None)
def features() -> dict[str, Any]:
    return _load("features.yaml")


@lru_cache(maxsize=None)
def brands() -> dict[str, Any]:
    return _load("brands.yaml")


def path(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p
