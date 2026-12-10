"""Modelo de Machine Learning: Gradient Boosting (HistGradientBoostingRegressor) sobre ln(preço).

* Restrições monotônicas iguais às do LP (equipamento nunca reduz o preço; idade/km nunca aumentam)
* Variáveis categóricas nativas (marca, carroceria, combustível, acabamento)
* Intervalo de preço justo por regressão quantílica (P10–P90)
* Valor de cada atributo por contrafactual: média de [preço previsto COM o item − SEM o item]
* Importância por permutação
* Predições out-of-fold para as linhas de treino
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.model_selection import KFold

from .. import config
from ..features import binary_keys, numeric_keys
from .design import CATEGORICALS, estimable_binary
from .hedonic import metrics, training_frame

log = logging.getLogger(__name__)


def _frame(df: pd.DataFrame, cats: dict[str, list[str]]) -> pd.DataFrame:
    X = pd.DataFrame(index=df.index)
    for k in numeric_keys() + binary_keys():
        X[k] = df[k].astype(float)
    for c in CATEGORICALS:
        X[c] = pd.Categorical(df[c].where(df[c].isin(cats[c]), "outros"), categories=cats[c])
    return X


def _model(X: pd.DataFrame, loss="squared_error", quantile=None) -> HistGradientBoostingRegressor:
    fcfg = config.features()
    mono = {}
    for k in numeric_keys():
        mono[k] = {"+": 1, "-": -1}.get(fcfg["numeric"][k]["sign"], 0)
    for k in binary_keys():
        mono[k] = {"+": 1, "-": -1}.get(fcfg["binary"][k]["sign"], 0)
    kw = dict(max_iter=500, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=15, l2_regularization=1.0,
              categorical_features="from_dtype", monotonic_cst=mono, random_state=0)
    if loss == "quantile":
        kw.update(loss="quantile", quantile=quantile, max_iter=300)
    return HistGradientBoostingRegressor(**kw)


def run(df: pd.DataFrame) -> dict:
    mcfg = config.sources()["modelo"]
    tr = training_frame(df).reset_index(drop=True)
    cats = {c: [v for v, n in tr[c].value_counts().items() if n >= 5 and v != "outros"] + ["outros"] for c in CATEGORICALS}
    Xtr, ytr, wtr = _frame(tr, cats), np.log(tr["price"].values), tr["w"].values
    X_all = _frame(df, cats)

    model = _model(Xtr).fit(Xtr, ytr, sample_weight=wtr)
    lo = _model(Xtr, "quantile", 0.10).fit(Xtr, ytr, sample_weight=wtr)
    hi = _model(Xtr, "quantile", 0.90).fit(Xtr, ytr, sample_weight=wtr)
    log.info("GBM treinado em %d linhas", len(tr))

    oof = np.full(len(tr), np.nan)
    for a, b in KFold(mcfg.get("cv_folds", 5), shuffle=True, random_state=1).split(Xtr):
        m = _model(Xtr).fit(Xtr.iloc[a], ytr[a], sample_weight=wtr[a])
        oof[b] = np.exp(m.predict(Xtr.iloc[b]))
    cv = metrics(tr["price"].values, oof)
    log.info("GBM CV: %s", cv)

    pred = pd.DataFrame(index=df.index)
    pred["gbm"] = np.exp(model.predict(X_all))
    pred["gbm_lo"] = np.exp(lo.predict(X_all))
    pred["gbm_hi"] = np.exp(hi.predict(X_all))
    pred["gbm_oof"] = pred["gbm"]
    pos = pd.Series(np.arange(len(df)), index=df["obs_id"].values)
    pred.iloc[pos.loc[tr["obs_id"].values].values, pred.columns.get_loc("gbm_oof")] = oof

    # ------------------------------------------ valor contrafactual de cada atributo
    rng = np.random.default_rng(0)
    S = Xtr.iloc[rng.choice(len(Xtr), min(len(Xtr), 2500), replace=False)]
    base = np.exp(model.predict(S))
    ate = {}
    for k in numeric_keys():
        S1 = S.copy()
        S1[k] = S1[k] + 1
        ate[k] = float(np.mean(np.exp(model.predict(S1)) - base))
    ok_bin = set(estimable_binary(Xtr))
    for k in binary_keys():
        if k not in ok_bin:
            continue
        S1, S0 = S.copy(), S.copy()
        S1[k], S0[k] = 1.0, 0.0
        ate[k] = float(np.mean(np.exp(model.predict(S1)) - np.exp(model.predict(S0))))
    for c in CATEGORICALS:  # prêmio de cada nível vs. nível de referência
        ref = config.features().get("categorical", {}).get(c, {}).get("reference") or cats[c][0]
        if ref not in cats[c]:
            ref = cats[c][0]
        S0 = S.copy()
        S0[c] = pd.Categorical([ref] * len(S0), categories=S[c].cat.categories)
        p0 = np.exp(model.predict(S0))
        for lv in cats[c]:
            if lv == ref:
                continue
            S1 = S.copy()
            S1[c] = pd.Categorical([lv] * len(S1), categories=S[c].cat.categories)
            ate[f"{c}={lv}"] = float(np.mean(np.exp(model.predict(S1)) - p0))

    # ------------------------------------------ importância por permutação
    P = Xtr.iloc[rng.choice(len(Xtr), min(len(Xtr), 3000), replace=False)]
    imp = permutation_importance(model, P, np.log(tr.loc[P.index, "price"].values), n_repeats=3, random_state=0,
                                 scoring="neg_mean_absolute_error")
    importance = {c: float(v) for c, v in zip(P.columns, imp.importances_mean)}

    return {"pred": pred, "cv": cv, "ate": ate, "importance": importance, "train_rows": len(tr)}


def ensemble(df: pd.DataFrame, lp: dict, mlres: dict) -> pd.DataFrame:
    """Combina LP-log e GBM em média geométrica; o peso é escolhido minimizando o erro
    mediano (MdAPE) das predições out-of-fold das linhas de treino (stacking simples)."""
    P, M = lp["pred"], mlres["pred"]
    train = df["obs_id"].isin(lp["train_ids"]).values
    y = df["price"].values[train]
    a, b = np.log(P["lp_log_oof"].values[train]), np.log(M["gbm_oof"].values[train])
    ok = np.isfinite(a) & np.isfinite(b)
    grid = np.linspace(0, 1, 21)
    errs = [np.median(np.abs(np.exp(w * a[ok] + (1 - w) * b[ok]) / y[ok] - 1)) for w in grid]
    w_lp = float(grid[int(np.argmin(errs))])
    w_ml = 1 - w_lp
    out = pd.DataFrame(index=df.index)
    out["estimado"] = np.exp(w_lp * np.log(P["lp_log"]) + w_ml * np.log(M["gbm"]))
    out["estimado_oof"] = np.exp(w_lp * np.log(P["lp_log_oof"]) + w_ml * np.log(M["gbm_oof"]))
    ratio = out["estimado"] / M["gbm"]
    out["faixa_min"] = M["gbm_lo"] * ratio
    out["faixa_max"] = M["gbm_hi"] * ratio
    out["lp_abs"] = P["lp_abs"]
    out["lp_log"] = P["lp_log"]
    out["gbm"] = M["gbm"]
    out.attrs["weights"] = {"lp_log": w_lp, "gbm": w_ml}
    return out
