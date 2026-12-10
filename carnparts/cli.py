"""Linha de comando do pipeline.

  python -m carnparts collect [--only catalogo,fipe,...]   # coleta
  python -m carnparts build                                # dataset + modelos + exportação para o site
  python -m carnparts run                                  # collect + build
  python -m carnparts status                               # resumo do banco
"""
from __future__ import annotations

import argparse
import json
import logging
import time

from . import config, db

log = logging.getLogger("carnparts")

STEPS = ["catalogo", "fipe", "fabricantes", "mercadolivre", "marketplaces", "classificados", "csv", "referencias", "noticias"]


def collect(only: list[str] | None = None) -> dict:
    cfg = config.sources()
    con = db.connect()
    results = {}
    for step in STEPS:
        if only and step not in only:
            continue
        started, t0 = db.now(), time.time()
        try:
            if step == "catalogo" and cfg["icarros_catalogo"].get("enabled"):
                from .sources import icarros_catalogo
                results[step] = icarros_catalogo.run(con, cfg["icarros_catalogo"])
            elif step == "fipe" and cfg["fipe"].get("enabled"):
                from .sources import fipe
                results[step] = fipe.run(con, cfg["fipe"])
            elif step == "fabricantes" and cfg["fabricantes"].get("enabled"):
                from .sources import fabricantes
                results[step] = fabricantes.run(con, cfg["fabricantes"])
            elif step == "mercadolivre" and cfg["mercadolivre"].get("enabled"):
                from .sources import listings
                results[step] = listings.run_mercadolivre(con, cfg["mercadolivre"])
            elif step == "marketplaces" and cfg["marketplaces"].get("enabled"):
                from .sources import marketplaces
                results[step] = marketplaces.run(con, cfg["marketplaces"])
            elif step == "classificados" and cfg["classificados"].get("enabled"):
                from .sources import listings
                results[step] = listings.run_classificados(con, cfg["classificados"])
            elif step == "csv" and cfg["importacao_csv"].get("enabled"):
                from .sources import listings
                results[step] = listings.run_csv_import(con, cfg["importacao_csv"])
            elif step == "referencias" and cfg["referencias"].get("enabled"):
                from .sources import news
                results[step] = news.run_references(con, cfg["referencias"])
            elif step == "noticias" and cfg["noticias"].get("enabled"):
                from .sources import news
                results[step] = news.run_news(con, cfg["noticias"])
            else:
                continue
        except Exception as exc:  # uma fonte com problema não derruba o pipeline
            log.exception("falha na etapa %s", step)
            results[step] = {"erro": repr(exc)}
        results[step]["segundos"] = round(time.time() - t0, 1)
        db.log_run(con, step, started, results[step])
        log.info("%s: %s", step, results[step])
    # privacidade: o banco é publicado junto com o site; nome de pessoa física não é guardado
    con.execute("UPDATE listings SET seller_name=NULL WHERE seller_type='particular' AND seller_name IS NOT NULL")
    con.commit()
    return results


def build() -> dict:
    from . import dataset, export
    from .models import hedonic, ml
    con = db.connect()
    t0 = time.time()
    df = dataset.build(con)
    log.info("dataset: %d observações", len(df))
    lp = hedonic.run(df)
    mlres = ml.run(df)
    out = export.run(con, df, lp, mlres)
    out["segundos"] = round(time.time() - t0, 1)
    db.log_run(con, "build", db.now(), out)
    return out


def status() -> dict:
    con = db.connect()
    q = lambda sql: con.execute(sql).fetchone()[0]
    return {
        "catalogo_versoes": q("SELECT COUNT(*) FROM catalog_versions"),
        "fipe_precos": q("SELECT COUNT(*) FROM fipe_prices"),
        "anuncios": q("SELECT COUNT(*) FROM listings"),
        "referencias": q("SELECT COUNT(*) FROM reference_prices"),
        "noticias": q("SELECT COUNT(*) FROM news_articles"),
        "mencoes_preco": q("SELECT COUNT(*) FROM news_mentions"),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="carnparts", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["collect", "build", "run", "status"])
    ap.add_argument("--only", help=f"etapas separadas por vírgula: {','.join(STEPS)}")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    only = a.only.split(",") if a.only else None
    res = {}
    if a.cmd in ("collect", "run"):
        res["coleta"] = collect(only)
    if a.cmd in ("build", "run"):
        res["build"] = build()
    if a.cmd == "status":
        res = status()
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
