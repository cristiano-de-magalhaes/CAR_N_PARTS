r"""Regressão quantílica com restrições, formulada como Programação Linear (solver HiGHS).

Modelo hedônico:   preço_i = b0 + Σ_j β_j · x_ij + e_i

Programa linear (τ = 0,5 -> mediana / desvio absoluto mínimo):

    min   Σ_i w_i [ τ·u_i + (1-τ)·v_i ]  +  λ Σ_j p_j (β⁺_j + β⁻_j)
    s.a.  Σ_j x_ij (β⁺_j - β⁻_j) + u_i - v_i = y_i        ∀ i
          β⁺, β⁻, u, v ≥ 0
          β⁻_j = 0  se o atributo j tem sinal "+"  (equipamento não pode reduzir o valor)
          β⁺_j = 0  se o atributo j tem sinal "-"  (idade, km)
          β_a - β_b ≥ 0 para pares de monotonicidade (a vale pelo menos b)

Vantagens sobre mínimos quadrados para dados de anúncios:
  * robusto a preços digitados errados/outliers (função de perda L1)
  * restrições de sinal/ordem garantem valores economicamente coerentes
  * τ ≠ 0,5 fornece as faixas de preço baixas/altas do mercado
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import sparse
from scipy.optimize import linprog


@dataclass
class QuantileLP:
    tau: float = 0.5
    l1_alpha: float = 0.0                 # λ relativo (multiplicado por n e pela escala de y)
    signs: dict[int, str] = field(default_factory=dict)   # índice da coluna -> "+", "-"
    monotone: list[tuple[int, int]] = field(default_factory=list)  # (a, b): β_a ≥ β_b
    unpenalized: tuple[int, ...] = (0,)   # intercepto
    coef_: np.ndarray | None = None
    status_: str | None = None

    def fit(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> "QuantileLP":
        n, p = X.shape
        w = np.ones(n) if w is None else np.asarray(w, float)
        w = w * n / w.sum()
        lam = self.l1_alpha * n * float(np.median(np.abs(y)) or 1.0) / max(p, 1)
        pen = np.full(p, lam)
        pen[list(self.unpenalized)] = 0.0
        # variáveis: [β⁺ (p), β⁻ (p), u (n), v (n)]
        c = np.concatenate([pen, pen, self.tau * w, (1 - self.tau) * w])
        Xs = sparse.csr_matrix(X)
        I = sparse.identity(n, format="csr")
        A_eq = sparse.hstack([Xs, -Xs, I, -I], format="csr")
        bounds = []
        for j in range(p):
            bounds.append((0, 0) if self.signs.get(j) == "-" else (0, None))
        for j in range(p):
            bounds.append((0, 0) if self.signs.get(j) == "+" else (0, None))
        bounds += [(0, None)] * (2 * n)
        A_ub = b_ub = None
        if self.monotone:
            rows = []
            for a, b in self.monotone:  # -(β_a) + β_b ≤ 0
                r = np.zeros(2 * p + 2 * n)
                r[a], r[p + a], r[b], r[p + b] = -1, 1, 1, -1
                rows.append(r)
            A_ub, b_ub = sparse.csr_matrix(np.array(rows)), np.zeros(len(rows))
        res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=y, bounds=bounds, method="highs")
        self.status_ = res.message
        if not res.success:
            raise RuntimeError(f"LP não convergiu: {res.message}")
        self.coef_ = res.x[:p] - res.x[p:2 * p]
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        return X @ self.coef_


def bootstrap(X, y, w, make, B: int = 25, n_sub: int | None = None, seed: int = 0) -> np.ndarray:
    """Coeficientes de B reamostragens (com reposição) -> intervalo de confiança empírico."""
    rng = np.random.default_rng(seed)
    n = len(y)
    m = min(n, n_sub or n)
    out = []
    for _ in range(B):
        idx = rng.integers(0, n, m)
        try:
            out.append(make().fit(X[idx], y[idx], None if w is None else w[idx]).coef_)
        except RuntimeError:
            continue
    return np.array(out)
