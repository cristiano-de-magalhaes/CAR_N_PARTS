"""Matriz de projeto (design matrix) compartilhada pelos modelos LP e de ML."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .. import config
from ..features import binary_keys, numeric_keys

CATEGORICALS = ["carroceria", "combustivel", "acabamento", "brand"]
CAT_LABEL = {"carroceria": "Carroceria", "combustivel": "Combustível", "acabamento": "Acabamento", "brand": "Marca"}


def estimable_binary(df: pd.DataFrame) -> list[str]:
    """Atributos binários com observações positivas *de fato* (valor 1, não imputado) suficientes para estimar
    um valor; itens raríssimos geram coeficientes instáveis (ex.: 1 anúncio com "airbag lateral")."""
    n_min = int(config.sources()["modelo"].get("min_positivos", 30))
    return [k for k in binary_keys() if k in df and df[k].std() > 1e-6 and int((df[k] >= 0.999).sum()) >= n_min]


@dataclass
class Design:
    columns: list[str] = field(default_factory=list)
    kinds: dict[str, str] = field(default_factory=dict)       # intercept | numeric | binary | categorical
    signs: dict[int, str] = field(default_factory=dict)
    references: dict[str, str] = field(default_factory=dict)  # categórica -> nível de referência
    levels: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def fit(cls, df: pd.DataFrame, categoricals=CATEGORICALS, min_count: int = 20) -> "Design":
        fcfg = config.features()
        d = cls()
        d.columns.append("intercepto")
        d.kinds["intercepto"] = "intercept"
        for k in numeric_keys():
            if df[k].std() > 1e-9:
                d.columns.append(k)
                d.kinds[k] = "numeric"
                sign = fcfg["numeric"][k]["sign"]
                if sign in "+-":
                    d.signs[len(d.columns) - 1] = sign
        for k in binary_keys():
            if k in df and k in estimable_binary(df):
                d.columns.append(k)
                d.kinds[k] = "binary"
                sign = fcfg["binary"][k]["sign"]
                if sign in "+-":
                    d.signs[len(d.columns) - 1] = sign
        for var in categoricals:
            counts = df[var].value_counts()
            ref = fcfg.get("categorical", {}).get(var, {}).get("reference")
            if ref not in counts.index:
                ref = counts.index[0]
            d.references[var] = ref
            levels = [lv for lv, c in counts.items() if lv != ref and c >= min_count]
            d.levels[var] = levels
            for lv in levels:
                col = f"{var}={lv}"
                d.columns.append(col)
                d.kinds[col] = "categorical"
        return d

    def matrix(self, df: pd.DataFrame) -> np.ndarray:
        X = np.zeros((len(df), len(self.columns)))
        for j, c in enumerate(self.columns):
            kind = self.kinds[c]
            if kind == "intercept":
                X[:, j] = 1.0
            elif kind in ("numeric", "binary"):
                X[:, j] = df[c].astype(float).values
            else:
                var, lv = c.split("=", 1)
                X[:, j] = (df[var].values == lv).astype(float)
        return X

    def monotone_pairs(self) -> list[tuple[int, int]]:
        pairs = []
        for m in config.features().get("monotone", []) or []:
            a, b = m.get("a"), m.get("b")
            if a in self.columns and b in self.columns:
                pairs.append((self.columns.index(a), self.columns.index(b)))
        return pairs
