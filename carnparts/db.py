"""Banco de dados SQLite do projeto."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog_versions (
    id TEXT PRIMARY KEY,            -- fonte:slug
    source TEXT NOT NULL,
    brand TEXT, model TEXT, version TEXT,
    year_model INTEGER,
    price REAL,                     -- preço sugerido pela fabricante (0 km)
    fuel TEXT, engine TEXT, power_cv REAL, torque_kgfm REAL,
    transmission TEXT, traction TEXT, body TEXT,
    specs_json TEXT, equipment_json TEXT,
    url TEXT, fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS fipe_prices (
    fipe_code TEXT NOT NULL,
    year_model INTEGER NOT NULL,    -- 32000 = 0 km
    fuel TEXT NOT NULL,
    brand TEXT, model_name TEXT, model_key TEXT,
    price REAL,
    ref_code INTEGER NOT NULL, ref_month TEXT,
    fetched_at TEXT,
    PRIMARY KEY (fipe_code, year_model, fuel, ref_code)
);

CREATE TABLE IF NOT EXISTS fipe_models (
    brand TEXT, brand_code TEXT, model_code TEXT, model_name TEXT, model_key TEXT,
    years_json TEXT, fetched_at TEXT,
    PRIMARY KEY (brand_code, model_code)
);

CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,            -- fonte:id_externo
    source TEXT NOT NULL, url TEXT,
    title TEXT, description TEXT,
    brand TEXT, model TEXT, version TEXT,
    year_model INTEGER, year_fab INTEGER,
    km REAL, price REAL,
    condition TEXT,                 -- novo | usado
    seller_type TEXT,               -- concessionaria | revendedor | particular
    seller_name TEXT, city TEXT, state TEXT,
    fuel TEXT, transmission TEXT, color TEXT, body TEXT,
    attrs_json TEXT,
    first_seen TEXT, last_seen TEXT
);

CREATE TABLE IF NOT EXISTS reference_prices (
    id TEXT PRIMARY KEY,
    source TEXT, label TEXT,
    brand TEXT, model TEXT, version TEXT, year_model INTEGER,
    price REAL, url TEXT, context TEXT,
    published_at TEXT, fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS news_articles (
    url TEXT PRIMARY KEY,
    source TEXT, label TEXT, title TEXT,
    published_at TEXT, summary TEXT, fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS news_mentions (
    id TEXT PRIMARY KEY,
    url TEXT, source TEXT,
    brand TEXT, model TEXT, price REAL, context TEXT,
    published_at TEXT, year_model INTEGER
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    step TEXT, started_at TEXT, finished_at TEXT, stats_json TEXT
);

CREATE INDEX IF NOT EXISTS ix_listings_bm ON listings(brand, model);
CREATE INDEX IF NOT EXISTS ix_fipe_key ON fipe_prices(brand, model_key);
CREATE INDEX IF NOT EXISTS ix_catalog_bm ON catalog_versions(brand, model);
"""


# colunas adicionadas depois da primeira versão do esquema (bancos antigos são migrados)
MIGRATIONS = [("news_mentions", "year_model", "INTEGER")]


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    p = config.path(os.environ.get("CARNPARTS_DB") or config.sources()["database"])
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=120)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, col, typ in MIGRATIONS:
        cols = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    return con


def upsert(con: sqlite3.Connection, table: str, rows: Iterable[dict[str, Any]],
           keep_first: tuple[str, ...] = ()) -> int:
    """INSERT OR REPLACE genérico. Colunas em keep_first preservam o valor antigo."""
    n = 0
    for row in rows:
        row = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
               for k, v in row.items()}
        cols = list(row)
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c not in keep_first)
        pk = _pk(con, table)
        sql = (f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders}) "
               f"ON CONFLICT({','.join(pk)}) DO UPDATE SET {updates}")
        con.execute(sql, [row[c] for c in cols])
        n += 1
    con.commit()
    return n


_PK_CACHE: dict[str, list[str]] = {}


def _pk(con: sqlite3.Connection, table: str) -> list[str]:
    if table not in _PK_CACHE:
        info = con.execute(f"PRAGMA table_info({table})").fetchall()
        _PK_CACHE[table] = [r["name"] for r in sorted(info, key=lambda r: r["pk"]) if r["pk"]]
    return _PK_CACHE[table]


def log_run(con: sqlite3.Connection, step: str, started: str, stats: dict) -> None:
    con.execute("INSERT INTO runs(step, started_at, finished_at, stats_json) VALUES (?,?,?,?)",
                (step, started, now(), json.dumps(stats, ensure_ascii=False)))
    con.commit()
