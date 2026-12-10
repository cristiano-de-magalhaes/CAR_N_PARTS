import json

import numpy as np

from carnparts.features import categorical, extract, fuel_from_text
from carnparts.matching import ModelIndex, mentions_with_prices
from carnparts.models.lp import QuantileLP
from carnparts.sources.icarros_catalogo import pretty_model
from carnparts.sources.listings import extract_listings, seller_type
from carnparts.text import canon_brand, model_key, parse_brl


def test_parse_brl():
    assert parse_brl("R$ 146.832,00") == 146832.0
    assert parse_brl("a partir de R$ 99 mil") == 99000.0
    assert parse_brl("R$ 1.234.567") == 1234567.0
    assert parse_brl(None) is None


def test_brands_and_models():
    assert canon_brand("VW - VolksWagen") == "Volkswagen"
    assert canon_brand("GM - Chevrolet") == "Chevrolet"
    assert canon_brand("Kia Motors") == "Kia"
    assert model_key("POLO Track 1.0 Flex 12V 5p") == "polo track"
    assert pretty_model("t-cross") == "T-Cross"
    assert pretty_model("polo-track") == "Polo Track"


def test_feature_extraction():
    f = extract(["Câmbio automático, teto solar panorâmico, Android Auto, vidros elétricos, único dono"])
    assert {"cambio_automatico", "teto_solar", "carplay", "multimidia", "vidros_eletricos", "unico_dono"} <= set(f)
    assert "eletrico" not in f  # "vidros elétricos" não é carro elétrico
    assert extract(["Amarok 3.0 V6 TDI 4x4 Aut."]).get("tracao_4x4") == 1
    assert fuel_from_text("AMAROK High.CD 2.0 16V TDI 4x4 Dies. Aut") == "diesel"
    assert fuel_from_text("Dolphin 44,9 kWh") == "eletrico"
    assert categorical("acabamento", ["1.0 170 TSI Highline Aut."]) == "topo"


def test_lp_recovers_coefficients_and_respects_signs():
    rng = np.random.default_rng(0)
    n = 800
    X = np.column_stack([np.ones(n), rng.integers(0, 2, n), rng.integers(0, 2, n), rng.uniform(0, 10, n)])
    beta = np.array([50.0, 8.0, 0.0, -3.0])
    y = X @ beta + rng.laplace(0, 1.0, n)
    y[:20] += 200  # outliers: a perda L1 deve ignorá-los
    m = QuantileLP(signs={1: "+", 2: "+", 3: "-"}).fit(X, y)
    assert np.allclose(m.coef_, beta, atol=0.6)
    assert m.coef_[2] >= 0 and m.coef_[3] <= 0


def test_news_mentions():
    idx = ModelIndex({("Volkswagen", "Polo"), ("Fiat", "Argo"), ("Chevrolet", "Onix Plus"), ("Chevrolet", "Onix")})
    txt = "O novo VW Polo custa R$ 99.990. Já o Chevrolet Onix Plus parte de R$ 112 mil."
    ms = mentions_with_prices(txt, idx)
    got = {(m["model"], m["price"]) for m in ms}
    assert ("Polo", 99990.0) in got and ("Onix Plus", 112000.0) in got


def test_jsonld_listing_extraction():
    ld = {"@context": "https://schema.org", "@type": "Car", "name": "Fiat Argo Drive 1.3", "brand": {"@type": "Brand", "name": "Fiat"},
          "model": "Argo", "vehicleModelDate": "2022", "mileageFromOdometer": {"value": "35.000", "unitCode": "KMT"},
          "offers": {"@type": "Offer", "price": 72990, "priceCurrency": "BRL", "seller": {"@type": "AutoDealer", "name": "Loja X"}},
          "url": "https://exemplo/anuncio/1"}
    html = f'<script type="application/ld+json">{json.dumps(ld)}</script>'
    rows = extract_listings(html, "teste")
    assert len(rows) == 1
    r = rows[0]
    assert r["brand"] == "Fiat" and r["model"] == "Argo" and r["price"] == 72990 and r["km"] == 35000


def test_seller_type():
    assert seller_type("Concessionária autorizada") == "concessionaria"
    assert seller_type("Loja") == "revendedor"
    assert seller_type("Particular") == "particular"


def test_news_filters_discounts_and_reads_year():
    idx = ModelIndex({("Nissan", "Kicks"), ("Chevrolet", "Onix")})
    ms = mentions_with_prices("3) Nissan Kicks SL 1.6 flex 2018 - a partir de R$ 62.990. "
                              "No Chevrolet Onix os descontos chegavam a até R$ 30 mil.", idx)
    assert [(m["model"], m["price"], m["year_model"]) for m in ms] == [("Kicks", 62990.0, 2018)]


def test_marketplace_parsers_and_seller_classification():
    from carnparts.sources.marketplaces import classify_seller, parse_chavesnamao, parse_napista
    assert classify_seller("Toyota Sorocaba Concessionária", "Toyota", None) == "concessionaria"
    assert classify_seller("Jeep Divena", "Jeep", True) == "concessionaria"
    assert classify_seller("Aragon Multimarcas", "Audi", None) == "revendedor"
    assert classify_seller("Rafael", "Honda", None) == "particular"
    nd = {"props": {"pageProps": {"searchResult": {"offers": [
        {"id": "abc", "versionName": "Fiat Toro 2.0 Tdi Volcano Auto 4wd", "makeName": "Fiat", "modelName": "TORO",
         "modelYear": 2022, "mileage": 41000, "price": 139900, "seller": "Auto Veiculos", "newVehicle": True,
         "sellerCommercialPartnerCode": 1, "location": {"uf": "SP", "city": "Campinas"}}]}}}}
    rows = parse_napista(f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(nd)}</script>', "u")
    r = rows[0]
    assert (r["brand"], r["model"], r["year_model"], r["km"], r["price"], r["state"]) == ("Fiat", "Toro", 2022, 41000, 139900.0, "SP")
    assert r["seller_type"] == "revendedor" and r["condition"] == "usado"  # "newVehicle" com 41 mil km não é 0 km
    ld = {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": {
        "@type": ["Product", "Car"], "name": "FIAT TORO 2027 1.3 T270 FREEDOM 4X2 4P", "model": "TORO",
        "url": "https://www.chavesnamao.com.br/carro/sp-sao-paulo/fiat-toro/id-123/", "brand": {"name": "FIAT"},
        "vehicleModelDate": "2027", "mileageFromOdometer": {"value": 0},
        "offers": {"price": "159900", "seller": {"@type": "Organization", "name": "ORIGINALE MULTIMARCAS"}}}}]}
    rows = parse_chavesnamao(f'<script type="application/ld+json">{json.dumps(ld)}</script>', "u")
    r = rows[0]
    assert (r["id"], r["version"], r["year_model"], r["state"], r["condition"]) == ("chavesnamao:123", "1.3 T270 FREEDOM 4X2 4P", 2027, "SP", "novo")
    assert r["seller_type"] == "revendedor"
