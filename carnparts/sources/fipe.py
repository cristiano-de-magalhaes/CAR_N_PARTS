"""Tabela FIPE: preço médio de mercado por código FIPE / ano-modelo.

Backends:
  * oficial    -> https://veiculos.fipe.org.br/api/veiculos/* (POST, o mesmo usado pelo site da FIPE)
  * parallelum -> https://parallelum.com.br/fipe/api/v1 (API comunitária, ~500 req/dia sem token)

A coleta é incremental: preços já salvos para a tabela de referência atual não são
baixados de novo, e cada execução respeita um orçamento máximo de requisições.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date

from .. import db
from ..http import PoliteSession
from ..text import canon_brand, model_key, norm, parse_brl

log = logging.getLogger(__name__)

OFICIAL = "https://veiculos.fipe.org.br/api/veiculos"
PARALLELUM = "https://parallelum.com.br/fipe/api/v1/carros"
HDR = {"Referer": "https://veiculos.fipe.org.br/", "Content-Type": "application/x-www-form-urlencoded",
       "X-Requested-With": "XMLHttpRequest"}


class Budget(Exception):
    pass


class FipeClient:
    def __init__(self, session: PoliteSession, backend: str, budget: int, token: str | None = None):
        self.s = session
        self.backend = backend
        self.budget = budget
        self.used = 0
        self.token = token
        self.ref_code: int | None = None
        self.ref_month: str | None = None

    def _spend(self):
        self.used += 1
        if self.used > self.budget:
            raise Budget()

    def _post(self, endpoint: str, data: dict, cache: bool = True):
        self._spend()
        r = self.s.post(f"{OFICIAL}/{endpoint}", data=data, headers=HDR, cache=cache, check_robots=False)
        if r is None or r.status_code >= 400:
            return None
        try:
            out = r.json()
        except ValueError:
            return None
        if isinstance(out, dict) and out.get("erro"):
            return None
        return out

    def _get(self, path: str, cache: bool = True):
        self._spend()
        headers = {"X-Subscription-Token": self.token} if self.token else None
        r = self.s.get(f"{PARALLELUM}{path}", headers=headers, cache=cache, check_robots=False)
        if r is None or r.status_code >= 400:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    # --------------------------------------------------------------- endpoints
    def reference(self):
        if self.backend == "oficial":
            tabs = self._post("ConsultarTabelaDeReferencia", {}, cache=False)
            if tabs:
                self.ref_code = int(tabs[0]["Codigo"])
                self.ref_month = tabs[0]["Mes"].strip()
                return
            log.warning("FIPE oficial indisponível; usando parallelum")
            self.backend = "parallelum"
        today = date.today()
        self.ref_code = today.year * 100 + today.month  # chave sintética para o mês corrente
        self.ref_month = today.strftime("%m/%Y")

    def brands(self) -> list[dict]:
        if self.backend == "oficial":
            data = self._post("ConsultarMarcas", {"codigoTabelaReferencia": self.ref_code, "codigoTipoVeiculo": 1})
            return [{"code": d["Value"], "name": d["Label"]} for d in data or []]
        data = self._get("/marcas")
        return [{"code": d["codigo"], "name": d["nome"]} for d in data or []]

    def models(self, brand_code: str) -> list[dict]:
        if self.backend == "oficial":
            data = self._post("ConsultarModelos", {"codigoTabelaReferencia": self.ref_code,
                                                   "codigoTipoVeiculo": 1, "codigoMarca": brand_code})
            return [{"code": str(d["Value"]), "name": d["Label"]} for d in (data or {}).get("Modelos", [])]
        data = self._get(f"/marcas/{brand_code}/modelos")
        return [{"code": str(d["codigo"]), "name": d["nome"]} for d in (data or {}).get("modelos", [])]

    def years(self, brand_code: str, model_code: str) -> list[str]:
        if self.backend == "oficial":
            data = self._post("ConsultarAnoModelo", {"codigoTabelaReferencia": self.ref_code, "codigoTipoVeiculo": 1,
                                                     "codigoMarca": brand_code, "codigoModelo": model_code})
            return [d["Value"] for d in data or []]
        data = self._get(f"/marcas/{brand_code}/modelos/{model_code}/anos")
        return [d["codigo"] for d in data or []]

    def price(self, brand_code: str, model_code: str, year_code: str) -> dict | None:
        year, fuel = year_code.split("-")
        if self.backend == "oficial":
            return self._post("ConsultarValorComTodosParametros", {
                "codigoTabelaReferencia": self.ref_code, "codigoTipoVeiculo": 1, "codigoMarca": brand_code,
                "codigoModelo": model_code, "anoModelo": year, "codigoTipoCombustivel": fuel,
                "tipoVeiculo": 1, "tipoConsulta": "tradicional"}, cache=False)
        return self._get(f"/marcas/{brand_code}/modelos/{model_code}/anos/{year_code}", cache=False)


def _catalog_models(con) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for r in con.execute("SELECT DISTINCT brand, model FROM catalog_versions"):
        out.setdefault(r["brand"], []).append(norm(r["model"]).replace("-", " "))
    return {b: sorted(set(m), key=len, reverse=True) for b, m in out.items()}


def match_catalog_model(name: str, models: list[str]) -> str | None:
    n = norm(name).replace("-", " ")
    for m in models:  # do mais longo para o mais curto
        if n == m or n.startswith(m + " "):
            return m
    return None


def run(con, cfg: dict) -> dict:
    session = PoliteSession(min_interval_s=cfg.get("min_interval_s", 0.6))
    client = FipeClient(session, cfg.get("backend", "oficial"), cfg.get("max_requests_per_run", 3000),
                        os.environ.get(cfg.get("parallelum_token_env", ""), None))
    stats = {"precos_novos": 0, "modelos": 0, "marcas": 0}
    try:
        client.reference()
        stats["referencia"] = client.ref_month
        wanted = {canon_brand(b) for b in cfg.get("brands", [])}
        cat_models = _catalog_models(con) if cfg.get("only_catalog_models", True) else {}
        min_year = date.today().year - int(cfg.get("years_back", 8))
        have = {(r[0], r[1], r[2]) for r in con.execute(
            "SELECT fipe_code, year_model, fuel FROM fipe_prices WHERE ref_code=?", (client.ref_code,))}
        have_names = {(r[0], r[1]) for r in con.execute(
            "SELECT model_name, year_model FROM fipe_prices WHERE ref_code=?", (client.ref_code,))}
        done_models = {(r[0], r[1]) for r in con.execute(
            "SELECT DISTINCT b.brand_code, b.model_code FROM fipe_models b "
            "JOIN fipe_prices p ON p.model_key=b.model_key AND p.ref_code=?", (client.ref_code,))}

        for b in client.brands():
            brand = canon_brand(b["name"])
            if wanted and brand not in wanted:
                continue
            stats["marcas"] += 1
            models = client.models(b["code"])
            allowed = cat_models.get(brand)
            sel = []
            for m in models:
                mk = match_catalog_model(m["name"], allowed) if allowed else None
                if allowed and not mk:
                    continue
                sel.append((m, mk or model_key(m["name"])))
            sel = sel[: int(cfg.get("max_models_per_brand", 400))]
            # prioriza modelos ainda não coletados nesta referência
            sel.sort(key=lambda t: (b["code"], t[0]["code"]) in done_models)
            for m, mk in sel:
                years = client.years(b["code"], m["code"])
                con.execute("INSERT OR REPLACE INTO fipe_models VALUES (?,?,?,?,?,?,?)",
                            (brand, b["code"], m["code"], m["name"], mk, json.dumps(years), db.now()))
                stats["modelos"] += 1
                for yc in years:
                    y = int(yc.split("-")[0])
                    if y != 32000 and y < min_year:
                        continue
                    if y == 32000 and not cfg.get("include_zero_km", True):
                        continue
                    if (m["name"], y) in have_names:
                        continue
                    p = client.price(b["code"], m["code"], yc)
                    if not p:
                        continue
                    key = (p["CodigoFipe"], int(p["AnoModelo"]), p["Combustivel"])
                    if key in have:
                        continue
                    db.upsert(con, "fipe_prices", [{
                        "fipe_code": p["CodigoFipe"], "year_model": int(p["AnoModelo"]),
                        "fuel": p["Combustivel"], "brand": brand, "model_name": p["Modelo"],
                        "model_key": mk, "price": parse_brl(p["Valor"]), "ref_code": client.ref_code,
                        "ref_month": (p.get("MesReferencia") or client.ref_month or "").strip(),
                        "fetched_at": db.now()}])
                    have.add(key)
                    have_names.add((m["name"], y))
                    stats["precos_novos"] += 1
                con.commit()
    except Budget:
        stats["orcamento_esgotado"] = True
        log.info("FIPE: orçamento de %d requisições atingido (continua na próxima execução)", client.budget)
    stats["requisicoes"] = client.used
    stats["backend"] = client.backend
    return stats
