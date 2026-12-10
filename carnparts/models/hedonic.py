"""Modelos hedônicos por Programação Linear.

1. LP absoluto (R$): valor INDEPENDENTE de cada atributo em reais, com intervalo de confiança
   por bootstrap — modelo global e um modelo por carroceria (hatch, sedã, SUV, picape...).
2. LP log: mediana de ln(preço) -> efeito percentual de cada atributo e estimativa do valor do
   veículo (componente do ensemble com o modelo de ML).
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from sklearn.model_selection import KFold

from .. import config
from .design import Design
from .lp import QuantileLP, bootstrap

log = logging.getLogger(__name__)


def training_frame(df: pd.DataFrame) -> pd.DataFrame:
    mcfg = config.sources()["modelo"]
    tr = df[df["kind"].isin(mcfg["train_kinds"])].copy()
    tr["w"] = tr["kind"].map(mcfg.get("weights", {})).fillna(1.0)
    return tr


def _sample(tr: pd.DataFrame, n: int, seed=0) -> pd.DataFrame:
    if len(tr) <= n:
        return tr
    # amostra estratificada por tipo de observação
    frac = n / len(tr)
    return tr.groupby("kind", group_keys=False).apply(lambda g: g.sample(max(1, int(len(g) * frac)), random_state=seed))


def _make(design: Design, tau=0.5, alpha=0.0):
    return lambda: QuantileLP(tau=tau, l1_alpha=alpha, signs=design.signs, monotone=design.monotone_pairs())


def fit_abs(tr: pd.DataFrame, design: Design, B: int, alpha: float) -> dict:
    X, y, w = design.matrix(tr), tr["price"].values / 1000.0, tr["w"].values
    model = _make(design, 0.5, alpha)().fit(X, y, w)
    boots = bootstrap(X, y, w, _make(design, 0.5, alpha), B=B, n_sub=min(len(y), 4000)) if B else np.empty((0, len(design.columns)))
    q25 = _make(design, 0.25, alpha)().fit(X, y, w).coef_
    q75 = _make(design, 0.75, alpha)().fit(X, y, w).coef_
    resid = y - model.predict(X)
    return {"design": design, "coef": model.coef_ * 1000, "boot": boots * 1000, "q25": q25 * 1000, "q75": q75 * 1000,
            "n": len(y), "mae": float(np.median(np.abs(resid)) * 1000)}


def fit_log(tr: pd.DataFrame, design: Design, alpha: float) -> dict:
    X, y, w = design.matrix(tr), np.log(tr["price"].values), tr["w"].values
    model = _make(design, 0.5, alpha)().fit(X, y, w)
    return {"design": design, "coef": model.coef_, "model": model}


def cv_log(tr: pd.DataFrame, design: Design, alpha: float, folds: int) -> np.ndarray:
    """Predições fora da amostra (out-of-fold) do LP log, em R$."""
    oof = np.full(len(tr), np.nan)
    X, y, w = design.matrix(tr), np.log(tr["price"].values), tr["w"].values
    for k, (a, b) in enumerate(KFold(folds, shuffle=True, random_state=1).split(X)):
        m = _make(design, 0.5, alpha)().fit(X[a], y[a], w[a])
        oof[b] = np.exp(m.predict(X[b]))
    return oof


def implied_values_log(design: Design, coef: np.ndarray, X: np.ndarray) -> dict[str, float]:
    """Valor implícito médio em R$ de cada atributo no modelo log (efeito de ligar o atributo)."""
    yhat = X @ coef
    out = {}
    for j, c in enumerate(design.columns):
        if design.kinds[c] == "intercept":
            continue
        b = coef[j]
        if design.kinds[c] == "numeric":
            out[c] = float(np.mean(np.exp(yhat) * (np.exp(b) - 1)))
        else:
            base = np.exp(yhat - b * X[:, j])
            out[c] = float(np.mean(base * (np.exp(b) - 1)))
    return out


def run(df: pd.DataFrame) -> dict:
    mcfg = config.sources()["modelo"]
    tr_all = training_frame(df)
    if len(tr_all) < 50:
        raise RuntimeError(f"dados insuficientes para modelar ({len(tr_all)} linhas de treino)")
    tr = _sample(tr_all, mcfg["max_rows_lp"]).reset_index(drop=True)
    alpha, B = mcfg.get("l1_alpha", 0.0), mcfg.get("bootstrap", 25)
    log.info("LP: %d linhas de treino (de %d)", len(tr), len(tr_all))

    design = Design.fit(tr)
    res: dict = {"train_rows": len(tr), "train_rows_total": len(tr_all)}
    res["abs_global"] = fit_abs(tr, design, B, alpha)
    log.info("LP absoluto global ok (%d colunas)", len(design.columns))

    res["abs_segment"] = {}
    for seg, g in tr.groupby("carroceria"):
        if len(g) < mcfg.get("min_rows_segment", 150) or seg == "outros":
            continue
        dseg = Design.fit(g, categoricals=["combustivel", "acabamento", "brand"], min_count=10)
        try:
            res["abs_segment"][seg] = fit_abs(g, dseg, max(10, B // 2), alpha)
        except RuntimeError as exc:
            log.warning("LP segmento %s: %s", seg, exc)
    log.info("LP por carroceria: %s", list(res["abs_segment"]))

    res["log"] = fit_log(tr, design, alpha)
    Xtr = design.matrix(tr)
    res["log"]["implied_rs"] = implied_values_log(design, res["log"]["coef"], Xtr)

    # ----------------------------------------------------- predições
    X_all = design.matrix(df)
    df_pred = pd.DataFrame(index=df.index)
    df_pred["lp_log"] = np.exp(res["log"]["model"].predict(X_all))
    df_pred["lp_abs"] = X_all @ (res["abs_global"]["coef"])
    for seg, m in res["abs_segment"].items():
        mask = (df["carroceria"] == seg).values
        df_pred.loc[mask, "lp_abs"] = m["design"].matrix(df[mask]) @ m["coef"]
    # out-of-fold para as linhas de treino (desvio honesto, sem "decorar" o próprio preço)
    oof = cv_log(tr, design, alpha, mcfg.get("cv_folds", 5))
    tr_ids = tr["obs_id"].values
    pos = pd.Series(np.arange(len(df)), index=df["obs_id"].values)
    df_pred["lp_log_oof"] = df_pred["lp_log"]
    df_pred.iloc[pos.loc[tr_ids].values, df_pred.columns.get_loc("lp_log_oof")] = oof
    res["pred"] = df_pred
    res["cv_log"] = metrics(tr["price"].values, oof)
    res["train_ids"] = tr_ids
    log.info("LP log CV: %s", res["cv_log"])
    return res


def metrics(y: np.ndarray, p: np.ndarray) -> dict:
    ok = np.isfinite(p) & (p > 0)
    y, p = y[ok], p[ok]
    ape = np.abs(p - y) / y
    ss_res = np.sum((np.log(y) - np.log(p)) ** 2)
    ss_tot = np.sum((np.log(y) - np.log(y).mean()) ** 2)
    return {"mae": float(np.mean(np.abs(p - y))), "mdape": float(np.median(ape)), "mape": float(np.mean(ape)),
            "r2_log": float(1 - ss_res / ss_tot), "within_10pct": float(np.mean(ape <= 0.10)), "n": int(len(y))}
