"""Reconhecimento de marca/modelo em texto livre e ligação entre fontes (anúncio <-> catálogo <-> FIPE)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from . import config
from .text import canon_brand, norm

# nomes de modelo que também são palavras comuns: exigem a marca por perto
AMBIGUOUS = {"up", "ka", "king", "tan", "seal", "shark", "song", "ora", "city", "fit", "one", "line", "max",
             "tank", "fox", "gol", "uno", "spin", "kicks", "march", "will", "dolphin", "argo", "polo", "toro",
             "pulse", "move", "go", "new", "e", "x", "a", "q", "s", "life", "mini", "c3", "x1", "ix", "1500"}


@dataclass
class ModelRef:
    brand: str
    model: str
    pattern: re.Pattern
    needs_brand: bool


class ModelIndex:
    def __init__(self, pairs: set[tuple[str, str]]):
        self.refs: list[ModelRef] = []
        brand_names = {}
        for canon, aliases in config.brands()["brands"].items():
            brand_names[canon] = [norm(canon)] + [norm(a) for a in aliases]
        self.brand_patterns = {b: re.compile(r"\b(" + "|".join(re.escape(a) for a in sorted(set(al), key=len, reverse=True)) + r")\b")
                               for b, al in brand_names.items()}
        for brand, model in sorted(pairs, key=lambda p: len(p[1]), reverse=True):
            m = norm(model).replace("-", "[- ]?")
            if not m or len(m) < 2:
                continue
            pat = re.compile(rf"(?<![a-z0-9]){m}(?![a-z0-9])")
            self.refs.append(ModelRef(brand, model, pat, norm(model) in AMBIGUOUS or len(norm(model)) <= 2))

    @classmethod
    def from_db(cls, con) -> "ModelIndex":
        pairs = set()
        for r in con.execute("SELECT DISTINCT brand, model FROM catalog_versions WHERE model IS NOT NULL"):
            pairs.add((r["brand"], r["model"]))
        for r in con.execute("SELECT DISTINCT brand, model_key FROM fipe_prices WHERE model_key IS NOT NULL AND model_key != ''"):
            if len(r["model_key"].split()) <= 2:
                pairs.add((r["brand"], r["model_key"].title()))
        return cls(pairs)

    def find(self, text: str) -> list[tuple[int, int, str, str]]:
        """Retorna [(início, fim, marca, modelo)] encontrados em text (já normalizado com norm())."""
        hits, taken = [], []
        for ref in self.refs:
            for m in ref.pattern.finditer(text):
                s, e = m.span()
                if any(s < te and e > ts for ts, te in taken):
                    continue
                if ref.needs_brand:
                    window = text[max(0, s - 25): e + 5]
                    if not self.brand_patterns.get(ref.brand) or not self.brand_patterns[ref.brand].search(window):
                        continue
                hits.append((s, e, ref.brand, ref.model))
                taken.append((s, e))
        return sorted(hits)


# valor precedido destas expressões não é preço do carro (desconto, faixa de orçamento, reajuste...)
NOT_PRICE = re.compile(r"(desconto|bonus|economi|mais barat|mais car|diferenca|a menos|reducao|corte|mais de|menos de|"
                       r"\bate|faixa d[aeo]s?|abaixo de|acima de|gastar|aumento|reajuste|alta de|queda de|subiu|caiu|"
                       r"entrada de|parcela|mensal|bonificacao|teto de)[^0-9]{0,14}$")
YEAR = re.compile(r"\b(19[89]\d|20[0-3]\d)\b")


def mentions_with_prices(text: str, index: ModelIndex, lo=20_000, hi=5_000_000) -> list[dict]:
    """Associa cada preço citado ao modelo mencionado mais próximo antes dele na mesma frase.
    Retorna também o ano-modelo quando citado entre o modelo e o preço (listas de usados)."""
    out = []
    for sent in re.split(r"(?<=[.!?;])\s+|\n+", text):
        if "R$" not in sent:
            continue
        ns = norm(sent.replace("R$", " rs "))
        hits = index.find(ns)
        if not hits:
            continue
        for pm in re.finditer(r"rs (\d{1,3}(?:[. ]\d{3})+|\d+)(?:[ ,](\d{2}))?( mil)?", ns):
            raw = pm.group(1).replace(".", "").replace(" ", "")
            v = float(raw) * (1000 if pm.group(3) else 1)
            if not lo <= v <= hi:
                continue
            if NOT_PRICE.search(ns[max(0, pm.start() - 40):pm.start()]):
                continue
            before = [h for h in hits if h[1] <= pm.start()]
            h = before[-1] if before else hits[0]
            ym = YEAR.search(ns[h[1]:pm.start()]) if h[1] <= pm.start() else None
            out.append({"brand": h[2], "model": h[3], "price": v, "context": sent.strip()[:400],
                        "year_model": int(ym.group(1)) if ym else None})
    return out


def best_match(query: str, choices: list[str], cutoff: int = 60) -> tuple[int, float] | None:
    if not choices:
        return None
    res = process.extractOne(norm(query), [norm(c) for c in choices], scorer=fuzz.token_set_ratio, score_cutoff=cutoff)
    return (res[2], res[1]) if res else None


def canon(brand: str | None) -> str | None:
    return canon_brand(brand)
