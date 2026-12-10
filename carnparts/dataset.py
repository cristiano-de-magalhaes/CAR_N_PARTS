"""Montagem do dataset de modelagem: uma linha por "observação de preço".

Tipos de observação (coluna kind):
  fabricante      preço sugerido 0 km (catálogo)
  concessionaria  anúncio de concessionária / loja oficial
  revendedor      anúncio de loja multimarcas
  particular      anúncio de pessoa física
  nao_informado   anúncio sem tipo de vendedor
  fipe            Tabela FIPE
  referencia      outras tabelas de mercado (Quatro Rodas, Autoesporte, KBB...)
  midia           preço citado em notícia

Cruzamento entre fontes: cada observação é ligada à versão de catálogo mais parecida
(mesma marca/modelo, similaridade de texto da versão), herdando potência, carroceria,
combustível e nível de acabamento. Equipamentos ausentes (FIPE, catálogo, referências)
são imputados pela prevalência observada em anúncios do mesmo modelo/acabamento.
"""
from __future__ import annotations

import json
import logging
from datetime import date

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from . import config
from .features import binary_keys, categorical, extract, fuel_from_text
from .text import body_for_model, canon_brand, norm

log = logging.getLogger(__name__)

NAME_FEATURES = {"cambio_automatico", "turbo", "tracao_4x4"}           # derivam do nome/ficha
HISTORY_FEATURES = {"blindado", "unico_dono", "revisoes_concessionaria"}  # só fazem sentido em anúncios
FUEL_MAP = {"flex": "flex", "gasolina": "gasolina", "diesel": "diesel", "hibrido": "hibrido", "eletrico": "eletrico",
            "alcool": "flex", "g": "gasolina", "d": "diesel"}


def equipment_keys() -> list[str]:
    return [k for k in binary_keys() if k not in NAME_FEATURES | HISTORY_FEATURES]


def _mkey(s: str | None) -> str:
    return norm(s).replace("-", " ")


class CatalogMatcher:
    def __init__(self, cat: pd.DataFrame):
        self.cat = cat
        self.by_bm: dict[tuple[str, str], pd.DataFrame] = {k: g for k, g in cat.groupby(["brand", "mkey"])}
        self.models_by_brand: dict[str, list[str]] = {}
        for (b, m) in self.by_bm:
            self.models_by_brand.setdefault(b, []).append(m)
        for b in self.models_by_brand:
            self.models_by_brand[b].sort(key=len, reverse=True)

    def model_for(self, brand: str, text: str) -> str | None:
        t = _mkey(text)
        for m in self.models_by_brand.get(brand, []):
            if t == m or t.startswith(m + " ") or f" {m} " in f" {t} ":
                return m
        return None

    def match(self, brand: str, model_text: str, version_text: str, price_hint: float | None = None):
        m = self.model_for(brand, f"{model_text} {version_text}") or self.model_for(brand, model_text)
        if not m:
            return None, None, 0.0
        g = self.by_bm[(brand, m)]
        q = _mkey(f"{model_text} {version_text}")
        if price_hint is not None and len(g) > 1 and not version_text:
            # sem versão (ex.: notícias): a versão de preço mais próximo
            i = int(np.argmin(np.abs(g["price"].values - price_hint)))
            return m, g.iloc[i], 50.0
        res = process.extractOne(q, (g["mkey"] + " " + g["version"].map(_mkey)).tolist(), scorer=fuzz.token_set_ratio)
        if not res:
            return m, None, 0.0
        return m, g.iloc[res[2]], float(res[1])


def version_tiers(versions) -> dict[str, str]:
    """Nível de acabamento pelo tercil de preço da versão dentro de (marca, modelo) no catálogo 0 km."""
    groups: dict[tuple, list] = {}
    for v in versions:
        groups.setdefault((v["brand"], v["model"]), []).append(v)
    out = {}
    for vs in groups.values():
        vs = sorted(vs, key=lambda v: v["price"])
        n = len(vs)
        for i, v in enumerate(vs):
            q = (i + 0.5) / n if n > 1 else 0.5
            out[v["id"]] = "entrada" if q < 1 / 3 else "topo" if q > 2 / 3 else "intermediario"
    return out


def _load(con, sql: str) -> pd.DataFrame:
    return pd.read_sql_query(sql, con)


def build(con) -> pd.DataFrame:
    this_year = date.today().year
    fcfg = config.features()

    # ------------------------------------------------------------- catálogo
    cat = _load(con, "SELECT * FROM catalog_versions WHERE price IS NOT NULL")
    if cat.empty:
        log.warning("catálogo vazio: o cruzamento entre fontes fica limitado")
        cat = pd.DataFrame(columns=["id", "brand", "model", "version", "year_model", "price", "fuel", "power_cv",
                                    "body", "equipment_json", "url", "transmission", "traction"])
    cat["mkey"] = cat["model"].map(_mkey)
    tiers = version_tiers(cat.to_dict("records"))
    cat["tier"] = cat["id"].map(tiers)
    cat["feats"] = cat["equipment_json"].map(lambda s: (json.loads(s or "{}").get("features") or {}))
    cat["body"] = cat.apply(lambda r: r["body"] or body_for_model(r["model"], r["version"]), axis=1)
    matcher = CatalogMatcher(cat)

    rows: list[dict] = []

    def add(kind, source, label, brand, model, version, year_model, km, price, *, texts, url=None, date_=None,
            equip_known=False, condition=None, state=None, price_hint=None, extra=None, fuel=None, body=None,
            seller=None):
        brand = canon_brand(brand)
        if not brand or not price or not (8_000 <= price <= 8_000_000):
            return
        mkey, cv, score = matcher.match(brand, model or "", version or "", price_hint)
        feats = extract(texts)
        if cv is not None and score >= 60:
            for k in NAME_FEATURES:
                if cv["feats"].get(k):
                    feats[k] = 1
        tier = (cv["tier"] if cv is not None and score >= 75 else None) or categorical("acabamento", [version]) or "intermediario"
        row = {
            "kind": kind, "source": source, "source_label": label, "brand": brand,
            "model": (cv["model"] if cv is not None else (model or "").strip().title()) or None,
            "version": version, "year_model": year_model, "km": km, "price": float(price), "url": url,
            "date": date_, "condition": condition, "state": state,
            "catalog_id": cv["id"] if cv is not None and score >= 60 else None, "match_score": score,
            "catalog_price": float(cv["price"]) if cv is not None and score >= 60 else None,
            "power_cv": float(cv["power_cv"]) if cv is not None and score >= 60 and pd.notna(cv["power_cv"]) else np.nan,
            "carroceria": body or (cv["body"] if cv is not None else None) or body_for_model(model, version),
            "combustivel": FUEL_MAP.get(norm(fuel or ""), None) or fuel_from_text(fuel, version, *(texts or [])) or (cv["fuel"] if cv is not None else None),
            "acabamento": tier, "equip_known": int(bool(equip_known)), "seller_name": seller,
        }
        for k in binary_keys():
            row[k] = float(feats.get(k, 0))
        if extra:
            row.update(extra)
        rows.append(row)

    for _, r in cat.iterrows():
        add("fabricante", r["source"], "Fabricante (preço sugerido)", r["brand"], r["model"], r["version"],
            r["year_model"], 0.0, r["price"], texts=[r["version"], r["transmission"], r["traction"]], url=r["url"],
            condition="novo", fuel=r["fuel"], body=r["body"])

    # ------------------------------------------------------------- anúncios
    lst = _load(con, "SELECT * FROM listings WHERE price IS NOT NULL")
    for _, r in lst.iterrows():
        kind = r["seller_type"] if r["seller_type"] in ("concessionaria", "revendedor", "particular") else "nao_informado"
        desc = r["description"] or ""
        texts = [r["title"], r["version"], desc, r["transmission"]]
        found = extract([desc])
        add(kind, r["source"], r["source"], r["brand"], r["model"], r["version"] or r["title"], r["year_model"],
            r["km"], r["price"], texts=texts, url=r["url"], date_=r["last_seen"],
            equip_known=len([k for k in found if k in equipment_keys()]) >= 2, condition=r["condition"],
            state=r["state"], fuel=r["fuel"], body=r["body"], seller=r["seller_name"])

    # ------------------------------------------------------------------ FIPE
    fipe = _load(con, """SELECT * FROM fipe_prices p WHERE ref_code = (SELECT MAX(ref_code) FROM fipe_prices)""")
    for _, r in fipe.iterrows():
        ym = this_year + 1 if r["year_model"] == 32000 else r["year_model"]
        add("fipe", "fipe", f"FIPE {r['ref_month']}", r["brand"], r["model_key"] or r["model_name"], r["model_name"],
            ym, None, r["price"], texts=[r["model_name"]], fuel=r["fuel"],
            condition="novo" if r["year_model"] == 32000 else "usado", extra={"fipe_code": r["fipe_code"]})

    # --------------------------------------------------- tabelas de referência
    ref = _load(con, "SELECT * FROM reference_prices")
    for _, r in ref.iterrows():
        add("referencia", r["source"], r["label"], r["brand"], r["model"], r["version"] or "", r["year_model"] or this_year,
            0.0, r["price"], texts=[r["version"], r["context"]], url=r["url"], date_=r["published_at"],
            price_hint=r["price"] if not r["version"] else None, condition="novo")

    # ---------------------------------------------------------------- mídia
    men = _load(con, "SELECT m.*, a.label, a.title FROM news_mentions m LEFT JOIN news_articles a ON a.url=m.url")
    for _, r in men.iterrows():
        used = pd.notna(r.get("year_model")) and r["year_model"] < this_year
        add("midia", r["source"], r["label"] or r["source"], r["brand"], r["model"], "",
            int(r["year_model"]) if used else this_year, None if used else 0.0, r["price"],
            texts=[r["context"]], url=r["url"], date_=r["published_at"], price_hint=None if used else r["price"],
            condition="usado" if used else "novo",
            extra={"context": r["context"], "title": r["title"]})

    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["obs_id"] = np.arange(len(df))

    # ----------------------------------------------------- variáveis numéricas
    ym = pd.to_numeric(df["year_model"], errors="coerce").fillna(this_year)
    df["idade_anos"] = (this_year - ym).clip(lower=0)
    km = pd.to_numeric(df["km"], errors="coerce")
    # km digitado de forma implausível ("999999999", 0 km num carro de 5 anos) -> tratado como ausente
    km = km.mask((km > 500_000) | ((km < 1_000) & (df["idade_anos"] >= 2)))
    expected_km = df["idade_anos"] * 12_000
    df["km_imputado"] = km.isna().astype(int)
    df["km"] = km.fillna(expected_km)
    df["km_10mil"] = df["km"] / 10_000
    pw = df["power_cv"].copy()
    for keys in (["brand", "model"], ["brand", "carroceria"], ["carroceria"]):
        pw = pw.fillna(df.assign(_p=pw).groupby(keys, dropna=False)["_p"].transform("median"))
    df["power_imputado"] = df["power_cv"].isna().astype(int)
    df["power_cv"] = pw.fillna(np.nanmedian(pw) if pw.notna().any() else 100.0)
    df["potencia_10cv"] = df["power_cv"] / 10

    # --------------------------------------------------- categóricas (defaults)
    df["carroceria"] = df["carroceria"].fillna("outros")
    df["combustivel"] = df["combustivel"].fillna("flex")
    df["acabamento"] = df["acabamento"].fillna("intermediario")

    # -------------------------------------------- imputação de equipamentos
    eq = equipment_keys()
    known = df[df["equip_known"] == 1]
    df["equip_imputado"] = 0
    if len(known) >= 30:
        unk = df["equip_known"] == 0
        df.loc[unk, "equip_imputado"] = 1
        for keys in (["brand", "model", "acabamento"], ["carroceria", "acabamento"], ["acabamento"]):
            prev = known.groupby(keys)[eq].mean()
            cnt = known.groupby(keys).size()
            prev = prev[cnt >= 5]
            m = df.loc[unk, keys].merge(prev, left_on=keys, right_index=True, how="left")[eq]
            m.index = df.index[unk]
            todo = df.loc[unk, eq].sum(axis=1) == 0  # ainda sem nenhum item
            for k in eq:
                fill = m[k].where(todo, np.nan)
                df.loc[unk, k] = np.where(fill.notna(), np.maximum(df.loc[unk, k], fill), df.loc[unk, k])
    # sanidade: preço muito fora do 0 km da versão (erro de digitação, aluguel, peça...) ou do mesmo
    # modelo/ano nos demais anúncios
    is_listing = df["kind"].isin(["concessionaria", "revendedor", "particular", "nao_informado"])
    ratio = df["price"] / df["catalog_price"]
    grp = df[is_listing].groupby(["brand", "model", "year_model"])["price"]
    med = grp.transform("median").reindex(df.index)
    cnt = grp.transform("size").reindex(df.index)
    peer = (cnt >= 5) & ((df["price"] / med > 3) | (df["price"] / med < 1 / 3))
    bad = is_listing & ((ratio > 2.2) | (ratio < 0.12) | (df["price"] < 5_000) | (df["price"] > 6_000_000) | peer)
    max_age = config.sources()["modelo"].get("max_idade_anos", 15)
    bad = bad | (is_listing & (df["idade_anos"] > max_age))
    if bad.any():
        log.info("removendo %d anúncios com preço implausível ou idade > %d anos", int(bad.sum()), max_age)
        df = df[~bad].reset_index(drop=True)
        df["obs_id"] = np.arange(len(df))
    return df
