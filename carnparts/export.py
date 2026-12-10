"""Exporta os resultados para JSON estático consumido pelo site (docs/ -> GitHub Pages)."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from . import config
from .features import binary_keys, feature_meta, numeric_keys
from .models.design import CAT_LABEL
from .models.hedonic import metrics
from .models.ml import ensemble

log = logging.getLogger(__name__)

LISTING_KINDS = ["concessionaria", "revendedor", "particular", "nao_informado"]
KIND_LABEL = {
    "fabricante": "Fabricante (0 km)", "concessionaria": "Concessionária", "revendedor": "Revendedor",
    "particular": "Particular", "nao_informado": "Anúncio (vendedor n/i)", "fipe": "Tabela FIPE",
    "referencia": "Referências (Quatro Rodas, etc.)", "midia": "Notícias",
}
CAT_VALUE_LABEL = {
    "hatch": "Hatch", "sedan": "Sedã", "suv": "SUV", "picape": "Picape", "minivan": "Minivan", "cupe": "Cupê/Conversível",
    "outros": "Outros", "flex": "Flex", "gasolina": "Gasolina", "diesel": "Diesel", "hibrido": "Híbrido",
    "eletrico": "Elétrico", "entrada": "Entrada", "intermediario": "Intermediário", "topo": "Topo de linha",
}


def _r(x, nd=0):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return None
    return round(float(x), nd) if nd else int(round(float(x)))


def _clean(o):
    """Converte NaN/inf/tipos numpy em valores JSON válidos."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return float(o) if np.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    if o is pd.NA or o is pd.NaT:
        return None
    return o


def _dump(name: str, obj) -> int:
    p = config.SITE_DATA_DIR / name
    p.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(_clean(obj), ensure_ascii=False, separators=(",", ":"), allow_nan=False, default=lambda o: None)
    p.write_text(txt, encoding="utf-8")
    return len(txt)


def _col_label(col: str) -> str:
    meta = feature_meta()
    if col in meta:
        return meta[col]["label"]
    if "=" in col:
        var, lv = col.split("=", 1)
        return f"{CAT_LABEL.get(var, var)}: {CAT_VALUE_LABEL.get(lv, lv)}"
    return col


def _col_group(col: str) -> str:
    meta = feature_meta()
    if col in meta:
        return meta[col]["group"]
    return CAT_LABEL.get(col.split("=")[0], "Outros")


def _abs_table(m: dict) -> dict:
    cols = m["design"].columns
    boot = m["boot"]
    out = {}
    for j, c in enumerate(cols):
        lo = hi = None
        if len(boot):
            lo, hi = np.percentile(boot[:, j], [5, 95])
        out[c] = {"v": _r(m["coef"][j]), "lo": _r(lo), "hi": _r(hi), "q25": _r(m["q25"][j]), "q75": _r(m["q75"][j])}
    return {"n": m["n"], "mae": _r(m["mae"]), "coef": out}


def run(con, df: pd.DataFrame, lp: dict, mlres: dict) -> dict:
    mcfg = config.sources()["modelo"]
    ens = ensemble(df, lp, mlres)
    df = df.copy()
    df["est"] = ens["estimado_oof"]
    df["est_full"] = ens["estimado"]
    df["lo"], df["hi"] = ens["faixa_min"], ens["faixa_max"]
    df["lp_abs"], df["lp_log"], df["gbm"] = ens["lp_abs"], ens["lp_log"], ens["gbm"]
    df["dev"] = df["price"] / df["est"] - 1
    train_mask = df["obs_id"].isin(lp["train_ids"])
    cv_ens = metrics(df.loc[train_mask, "price"].values, df.loc[train_mask, "est"].values)
    sizes = {}

    # ------------------------------------------------------------ features.json
    meta = feature_meta()
    cols_all = lp["abs_global"]["design"].columns
    prevalence = {k: _r(df.loc[train_mask, k].mean(), 3) for k in binary_keys()}
    feat = {
        "meta": {c: {"label": _col_label(c), "group": _col_group(c),
                     "kind": lp["abs_global"]["design"].kinds.get(c, "categorical"),
                     "sign": meta.get(c, {}).get("sign", "free"), "unit": meta.get(c, {}).get("unit")}
                 for c in set(cols_all) | set(mlres["ate"])},
        "references": lp["abs_global"]["design"].references,
        "lp_abs": {"global": _abs_table(lp["abs_global"]),
                   "segments": {s: _abs_table(m) for s, m in lp["abs_segment"].items()}},
        "lp_log": {c: {"pct": _r(np.exp(b) - 1, 4), "rs": _r(lp["log"]["implied_rs"].get(c))}
                   for c, b in zip(lp["log"]["design"].columns, lp["log"]["coef"]) if c != "intercepto"},
        "gbm": {c: {"rs": _r(v)} for c, v in mlres["ate"].items()},
        "importance": {c: _r(v, 4) for c, v in mlres["importance"].items()},
        "prevalence": prevalence,
        "segment_labels": {s: CAT_VALUE_LABEL.get(s, s) for s in lp["abs_segment"]},
    }
    sizes["features.json"] = _dump("features.json", feat)

    # --------------------------------------------------------- observations.json
    keep_kinds = df["kind"].isin(LISTING_KINDS)
    lst = df[keep_kinds]
    maxn = mcfg.get("max_listings_export", 15000)
    if len(lst) > maxn:
        lst = lst.sample(maxn, random_state=0)
    obs = pd.concat([df[~keep_kinds], lst]).sort_values("obs_id")
    bkeys = binary_keys()
    fx = obs[bkeys].clip(0, 1).mul(9).round().astype(int).astype(str).agg("".join, axis=1)
    columns = {
        "id": obs["obs_id"].tolist(), "k": obs["kind"].tolist(), "s": obs["source_label"].tolist(),
        "b": obs["brand"].tolist(), "m": obs["model"].tolist(), "v": obs["version"].fillna("").str.slice(0, 80).tolist(),
        "y": obs["year_model"].map(lambda x: _r(x) if pd.notna(x) else None).tolist(),
        "km": obs["km"].map(_r).tolist(), "p": obs["price"].map(_r).tolist(),
        "e": obs["est"].map(_r).tolist(), "lo": obs["lo"].map(_r).tolist(), "hi": obs["hi"].map(_r).tolist(),
        "la": obs["lp_abs"].map(_r).tolist(),
        "u": obs["url"].where(obs["url"].notna(), None).tolist(), "st": obs["state"].where(obs["state"].notna(), None).tolist(),
        "c": obs["carroceria"].tolist(), "f": obs["combustivel"].tolist(), "a": obs["acabamento"].tolist(),
        "pw": obs["power_cv"].map(_r).tolist(), "fx": fx.tolist(), "ag": obs["idade_anos"].map(_r).tolist(),
        "ei": obs["equip_imputado"].astype(int).tolist(),
    }
    sizes["observations.json"] = _dump("observations.json", {"bkeys": bkeys, "columns": columns})

    # -------------------------------------------------------------- coef.json
    def coef_block(m):
        d = m["design"]
        return {"columns": d.columns, "kinds": d.kinds, "coef": [_r(v) for v in m["coef"]],
                "labels": {c: _col_label(c) for c in d.columns}}
    sizes["coef.json"] = _dump("coef.json", {
        "global": coef_block(lp["abs_global"]),
        "segments": {s: coef_block(m) for s, m in lp["abs_segment"].items()},
        "numeric": numeric_keys()})

    # ------------------------------------------------------------ summary.json
    sizes["summary.json"] = _dump("summary.json", summaries(con, df))

    # --------------------------------------------------------------- news.json
    sizes["news.json"] = _dump("news.json", news(con, df))

    # --------------------------------------------------------------- meta.json
    runs = {r["step"]: {"quando": r["finished_at"], "stats": json.loads(r["stats_json"] or "{}")}
            for r in con.execute("SELECT step, finished_at, stats_json FROM runs WHERE id IN (SELECT MAX(id) FROM runs GROUP BY step)")}
    fipe_ref = con.execute("SELECT ref_month FROM fipe_prices ORDER BY ref_code DESC LIMIT 1").fetchone()
    n_real = int(df["kind"].isin(LISTING_KINDS).sum())
    meta_out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fipe_ref": fipe_ref[0] if fipe_ref else None,
        "counts": {k: int(v) for k, v in df["kind"].value_counts().items()},
        "kind_labels": KIND_LABEL, "cat_labels": CAT_VALUE_LABEL,
        "listings_real": n_real,
        "brands": int(df["brand"].nunique()), "models": int(df["model"].nunique()),
        "sources": sorted(df["source_label"].dropna().unique().tolist()),
        "metrics": {"lp_log": lp["cv_log"], "gbm": mlres["cv"], "ensemble": cv_ens,
                    "lp_abs_mae": lp["abs_global"]["mae"]},
        "ensemble_weights": ens.attrs["weights"], "train_rows": lp["train_rows"],
        "train_rows_total": lp["train_rows_total"], "runs": runs,
    }
    sizes["meta.json"] = _dump("meta.json", meta_out)
    log.info("exportado: %s", sizes)
    return {"arquivos": sizes, "metricas": meta_out["metrics"]}


def _box(s: pd.Series) -> dict | None:
    s = s.dropna()
    if len(s) < 3:
        return None
    q = np.percentile(s, [5, 25, 50, 75, 95])
    return {"n": int(len(s)), "p5": _r(q[0], 4), "q1": _r(q[1], 4), "med": _r(q[2], 4), "q3": _r(q[3], 4),
            "p95": _r(q[4], 4), "mean": _r(s.mean(), 4)}


def summaries(con, df: pd.DataFrame) -> dict:
    out: dict = {}
    d = df[np.isfinite(df["dev"])]
    out["by_kind"] = {k: _box(g["dev"]) for k, g in d.groupby("kind")}
    # marca x tipo
    bk = d.groupby(["brand", "kind"])["dev"].agg(["median", "count"]).reset_index()
    out["brand_kind"] = [{"b": r.brand, "k": r.kind, "med": _r(r.median, 4), "n": int(r.count)} for r in bk.itertuples() if r.count >= 3]
    # modelo x tipo (mediana de preço e de desvio)
    mk = d.groupby(["brand", "model", "kind"]).agg(med_dev=("dev", "median"), med_p=("price", "median"),
                                                   med_e=("est", "median"), n=("dev", "size")).reset_index()
    out["model_kind"] = [{"b": r.brand, "m": r.model, "k": r.kind, "dev": _r(r.med_dev, 4), "p": _r(r.med_p),
                          "e": _r(r.med_e), "n": int(r.n)} for r in mk.itertuples() if r.model]
    # 0 km: fabricante x concessionária x FIPE 0 km x modelo, por modelo
    zero = d[(d["idade_anos"] <= 0) & (d["km"] < 1000)]
    zk = zero.groupby(["brand", "model", "kind"]).agg(p=("price", "median"), e=("est", "median"), n=("price", "size")).reset_index()
    out["zero_km"] = [{"b": r.brand, "m": r.model, "k": r.kind, "p": _r(r.p), "e": _r(r.e), "n": int(r.n)} for r in zk.itertuples() if r.model]
    # depreciação: FIPE por marca/carroceria (retenção relativa ao 0 km/ano mais novo do mesmo código)
    out["depreciation"] = depreciation(con, df)
    # anúncios por idade: preço/estimativa (retenção observada no mercado)
    lst = d[d["kind"].isin(LISTING_KINDS)]
    out["dev_by_age"] = [{"k": k, "age": int(a), **(_box(g["dev"]) or {})} for (k, a), g in lst.groupby(["kind", "idade_anos"]) if len(g) >= 5 and a <= 12]
    out["kinds_by_state"] = [{"st": s, "k": k, "med": _r(g["dev"].median(), 4), "n": int(len(g))}
                             for (s, k), g in lst.groupby(["state", "kind"]) if len(g) >= 5]
    # prevalência de cada item por acabamento (anúncios com equipamentos informados)
    known = df[df["equip_known"] == 1]
    out["prevalence_by_tier"] = {t: {k: _r(g[k].mean(), 3) for k in binary_keys()} for t, g in known.groupby("acabamento")}
    return out


def depreciation(con, df: pd.DataFrame) -> dict:
    rows = pd.read_sql_query("SELECT brand, model_key, fipe_code, year_model, price FROM fipe_prices "
                             "WHERE ref_code=(SELECT MAX(ref_code) FROM fipe_prices)", con)
    if rows.empty:
        return {}
    this_year = date.today().year
    rows["age"] = np.where(rows["year_model"] == 32000, 0, (this_year - rows["year_model"]).clip(lower=0))
    base = rows.sort_values("age").groupby("fipe_code").first()[["price", "age"]].rename(columns={"price": "p0", "age": "a0"})
    rows = rows.join(base, on="fipe_code")
    rows = rows[rows["a0"] == 0]  # só códigos com 0 km/ano corrente como base
    rows["ret"] = rows["price"] / rows["p0"]
    body = df.drop_duplicates("fipe_code").set_index("fipe_code")["carroceria"] if "fipe_code" in df else pd.Series(dtype=str)
    rows["body"] = rows["fipe_code"].map(body)
    out = {"brand": {}, "body": {}}
    for b, g in rows.groupby("brand"):
        curve = g.groupby("age")["ret"].median()
        if len(curve) >= 3:
            out["brand"][b] = {int(a): _r(v, 4) for a, v in curve.items() if a <= 12}
    for b, g in rows.dropna(subset=["body"]).groupby("body"):
        curve = g.groupby("age")["ret"].median()
        if len(curve) >= 3:
            out["body"][b] = {int(a): _r(v, 4) for a, v in curve.items() if a <= 12}
    return out


def news(con, df: pd.DataFrame) -> dict:
    arts = pd.read_sql_query("SELECT url, label, title, published_at, summary FROM news_articles ORDER BY published_at DESC LIMIT 150", con)
    mid = df[df["kind"] == "midia"]
    ments = {}
    for r in mid.itertuples():
        ments.setdefault(r.url, []).append({"b": r.brand, "m": r.model, "p": _r(r.price), "e": _r(r.est), "dev": _r(r.dev, 4)})
    return {"articles": [{"u": a.url, "l": a.label, "t": a.title, "d": a.published_at, "s": (a.summary or "")[:280],
                          "mentions": ments.get(a.url, [])} for a in arts.itertuples()]}
