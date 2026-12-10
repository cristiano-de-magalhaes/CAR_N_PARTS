# CAR N PARTS — quanto vale cada atributo de um carro no Brasil

Pipeline de dados e site estático (GitHub Pages) que:

1. **Coleta** preços de veículos novos e usados no Brasil de várias fontes: fabricantes (preço sugerido 0 km),
   concessionárias, revendedores, particulares, **Tabela FIPE**, tabelas de referência (Quatro Rodas, Autoesporte, KBB/Molicar)
   e preços citados em **notícias** automotivas. Tudo vai para um banco SQLite.
2. **Cruza** as fontes (anúncio ↔ versão de catálogo ↔ código FIPE) e extrai ~30 **atributos** de cada veículo
   (câmbio automático, turbo, 4x4, teto solar, couro, ADAS, CarPlay, câmera de ré, idade, km, potência…).
3. **Modela** o preço com **Programação Linear** (regressão quantílica com restrições) para obter o **valor de cada
   atributo de forma independente**, em R$ e em %, e combina o LP com **Machine Learning** (Gradient Boosting)
   para estimar o **valor justo de cada veículo**.
4. **Publica** dashboards interativos comparando o que fabricantes, concessionárias, revendedores, particulares,
   FIPE, revistas e notícias cobram/citam frente ao valor estimado pelo modelo.

```
           ┌─────────────── coleta (python -m carnparts collect) ───────────────┐
 iCarros catálogo 0km ─┐                                                       │
 FIPE oficial ─────────┤                                                       │
 Mercado Livre (API) ──┤                                                       │
 Classificados JSON-LD ┼──► data/carnparts.sqlite ──► dataset.py ──► LP (HiGHS) ┐
 CSV importado ────────┤                              (cruzamento,   ML (GBM)  ├─► export.py ──► docs/data/*.json ──► docs/ (GitHub Pages)
 Quatro Rodas/Autoesp. ┤                               atributos)    ensemble  ┘
 RSS de notícias ──────┘
```

## Estrutura

| Caminho | Conteúdo |
|---|---|
| `carnparts/sources/` | Coletores: `fipe.py`, `icarros_catalogo.py`, `marketplaces.py` (NaPista, Mobiauto, Chaves na Mão), `listings.py` (Mercado Livre, classificados genéricos, CSV), `news.py` (notícias e tabelas de referência) |
| `carnparts/http.py` | Cliente HTTP "educado": `robots.txt`, intervalo mínimo por domínio, retries, cache em disco |
| `carnparts/features.py` + `config/features.yaml` | Dicionário de atributos (regex, grupo, sinal esperado) |
| `carnparts/dataset.py` | Cruzamento entre fontes, imputação de potência/equipamentos, variáveis do modelo |
| `carnparts/models/lp.py` | Regressão quantílica como programa linear (scipy/HiGHS) |
| `carnparts/models/hedonic.py` | Modelos LP: absoluto (R$, global e por carroceria, IC por bootstrap) e log (%) |
| `carnparts/models/ml.py` | Gradient Boosting monotônico, quantis P10/P90, valor contrafactual dos atributos, ensemble |
| `carnparts/export.py` | Gera os JSON consumidos pelo site |
| `docs/` | Site estático (HTML + JS + ECharts, sem etapa de build) |
| `config/sources.yaml` | Fontes, limites de coleta e parâmetros do modelo |
| `config/brands.yaml` | Normalização de marcas, marcas premium, carroceria por modelo |
| `.github/workflows/site.yml` | Coleta semanal + modelos + deploy no GitHub Pages |

## Rodando localmente

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python -m carnparts collect          # todas as fontes habilitadas (pode levar 1-2 h na 1ª vez)
python -m carnparts collect --only catalogo,fipe,noticias   # só algumas etapas
python -m carnparts build            # dataset + LP + ML + JSON do site
python -m carnparts status           # resumo do banco

python -m http.server 8000 --directory docs   # abra http://localhost:8000
```

Etapas disponíveis: `catalogo, fipe, fabricantes, mercadolivre, classificados, csv, referencias, noticias`.
A ordem importa na primeira execução: o **catálogo** define quais modelos a coleta da FIPE busca e o vocabulário
de modelos usado para reconhecer preços em notícias.

Testes: `pip install pytest && python -m pytest -q`.

## Publicando no GitHub Pages

1. Crie um repositório no GitHub e envie este projeto (`git push`).
2. Em **Settings → Pages → Build and deployment → Source**, escolha **GitHub Actions**.
3. (Opcional) Em **Settings → Secrets and variables → Actions** cadastre os segredos das fontes com token
   (veja abaixo) e a variável `CARNPARTS_CONTACT` (e-mail ou URL de contato que vai no User-Agent do robô).
4. O workflow `.github/workflows/site.yml`:
   - a cada `push` na `main` publica a pasta `docs/`;
   - toda segunda-feira (ou manualmente em **Actions → Coleta, modelo e site → Run workflow**) coleta, roda os
     modelos, commita `data/carnparts.sqlite` + `docs/data/` e republica o site.

O site é 100% estático: lê `docs/data/*.json`. Não há servidor nem chave exposta no navegador.

## Fontes de dados

| Fonte | Tipo no modelo | Como é coletada | Observações |
|---|---|---|---|
| Catálogo 0 km (iCarros) | `fabricante` | HTML das páginas de versão | Preço sugerido à vista, potência, torque, câmbio, tração, dimensões. A seção de equipamentos do site é um bloco genérico (mesmos itens para toda versão) e por isso é ignorada. |
| Tabela FIPE | `fipe` | API do site oficial (`veiculos.fipe.org.br`) ou API comunitária Parallelum | Incremental, com orçamento de requisições por execução. |
| Mercado Livre | concessionária / revendedor / particular | **API oficial** (OAuth) | Defina `MELI_ACCESS_TOKEN`, ou `MELI_CLIENT_ID` + `MELI_CLIENT_SECRET` + `MELI_REFRESH_TOKEN`. Loja oficial → concessionária; `car_dealer` → revendedor. |
| **Marketplaces: NaPista, Mobiauto, Chaves na Mão** | concessionária / revendedor / particular | Páginas de busca por modelo (`__NEXT_DATA__` e JSON-LD), só em caminhos liberados no `robots.txt` | Uma busca por modelo do catálogo + `modelos_extra` (fora de linha comuns em usados). Vendedor: nome com a marca/"concessionária" → concessionária; loja identificada pelo site, nome comercial (veículos, multimarcas…) ou 3+ anúncios do mesmo vendedor → revendedor; demais → particular. Verifique os termos de uso de cada site antes de redistribuir os dados. |
| Outros classificados (Webmotors, OLX…) | idem | Extrator genérico de JSON-LD / `__NEXT_DATA__` | Webmotors, OLX e Mercado Livre sem token respondem **HTTP 403** a robôs a partir de datacenters; habilite só respeitando os termos de uso de cada site. |
| CSV importado | idem | `data/import/*.csv` | Forma recomendada de trazer dados obtidos legitimamente de qualquer fonte. Modelo em `data/exemplo_importacao.csv`. |
| Quatro Rodas, Autoesporte (tabelas/listas de preço) | `referencia` | Artigos de preço descobertos via RSS + URLs fixas configuráveis | Lê `<table>` com modelo/versão/preço; sem tabela, usa frases "Modelo … R$ X". |
| KBB / Molicar | `referencia` | Configurável (desabilitado) | `kbb.com.br` redireciona para `molicar.com.br`, cujo conteúdo é pago. Adicione URLs se tiver acesso. |
| Notícias (Quatro Rodas, Autoesporte, Motor1, AutoPapo, Notícias Automotivas) | `midia` | RSS + artigo completo | Cada preço citado é associado ao modelo mencionado mais próximo na frase. |

**Boas práticas e aspectos legais.** O coletor respeita `robots.txt`, espaça as requisições por domínio, usa cache e
se identifica no User-Agent. Leia os Termos de Uso de cada site antes de habilitar uma fonte: alguns proíbem
coleta ou armazenamento (por exemplo, o *Carros na Web* proíbe armazenar seu conteúdo e por isso **não** é usado).
Prefira APIs oficiais e importação de CSV. Os dados são para pesquisa; não republique conteúdo de terceiros.

### Somente dados reais

O projeto não gera nem simula dados: todas as observações vêm das fontes acima. Se nenhuma fonte de anúncios
responder, o modelo é treinado só com preços sugeridos 0 km e Tabela FIPE, e o site mostra um aviso.

Limpeza aplicada aos anúncios (em `dataset.py`):

* km acima de 500 mil ou ~0 km em carro com 2+ anos → tratado como ausente (imputado por idade × 12 mil km);
* preço fora de R$ 5 mil–R$ 6 milhões, a mais de 2,2× / menos de 0,12× do 0 km da versão, ou a mais de 3× / menos
  de 1/3 da mediana do mesmo modelo e ano → descartado;
* carros com mais de `modelo.max_idade_anos` (15) anos → descartados (em geral outra geração do modelo).

## Modelos

### 1. Programação Linear — valor independente de cada atributo

Modelo hedônico `preço = base + Σ βⱼ·xⱼ`, ajustado por **regressão quantílica (mediana)** escrita como programa linear
e resolvida com o HiGHS (`scipy.optimize.linprog`):

```
min  Σᵢ wᵢ·[τ·uᵢ + (1−τ)·vᵢ] + λ·Σⱼ(βⱼ⁺ + βⱼ⁻)
s.a. Σⱼ xᵢⱼ(βⱼ⁺ − βⱼ⁻) + uᵢ − vᵢ = preçoᵢ        ∀i
     βⱼ⁻ = 0 para atributos com sinal "+" (equipamentos, potência)
     βⱼ⁺ = 0 para atributos com sinal "−" (idade, km)
     βₐ ≥ β_b para pares de monotonicidade (config/features.yaml → monotone)
     β⁺, β⁻, u, v ≥ 0
```

* **Por que LP e não mínimos quadrados?** A perda L1 é robusta a anúncios com preço errado, e as restrições
  garantem valores coerentes (um item de série nunca "vale negativo").
* **Saídas:** valor em R$ de cada atributo (global e por carroceria), IC 90% por *bootstrap*, quantis τ=0,25/0,75,
  e uma versão sobre ln(preço) com o **efeito percentual** e o valor implícito médio em R$.
* **Pesos por fonte** (`modelo.weights`) e quais tipos entram no treino (`modelo.train_kinds`) são configuráveis.

### 2. Machine Learning

`HistGradientBoostingRegressor` sobre ln(preço) com as **mesmas restrições monotônicas** do LP, marca/carroceria/
combustível/acabamento como variáveis categóricas nativas, quantis P10/P90 para a **faixa de preço justo**,
**valor contrafactual** de cada atributo (prever o mesmo carro com e sem o item) e importância por permutação.

### 3. Estimativa final (ensemble)

Média geométrica LP-log + GBM, com peso escolhido para minimizar o erro mediano das predições *out-of-fold*. Para as
linhas de treino, o site mostra a predição *out-of-fold* (o modelo não viu aquele preço), então o desvio
"preço cobrado vs. estimado" é honesto.

### Imputação de equipamentos

A lista de equipamentos vem da seção **Opcionais** das páginas de anúncio do Chaves na Mão (amostra de até
`max_detalhes` anúncios por execução, intercalada entre modelos) e das descrições do Mercado Livre/CSV, quando
existirem. Catálogo, FIPE e os demais anúncios não trazem lista confiável: nessas linhas cada item recebe a
**probabilidade** observada nos anúncios com opcionais do mesmo modelo e nível de acabamento (depois
carroceria+acabamento, depois acabamento).
No site, esses itens aparecem com `*` na decomposição.

## Dashboards

| Aba | O que mostra |
|---|---|
| Visão geral | KPIs, distribuição do desvio (preço ÷ estimado − 1) por tipo de fonte, composição da base, precisão |
| Valor dos atributos | Valor de cada atributo (LP R$ com IC, LP %, ML contrafactual, LP × ML), por segmento; prêmios de marca/carroceria/combustível/acabamento |
| Cobrado × estimado | Dispersão preço × estimado (log), mapa de calor marca × fonte, comparação modelo a modelo entre fabricante, concessionária, revenda, particular, FIPE e referências |
| Explorador de veículo | Cascata (*waterfall*) decompondo o valor do carro atributo a atributo, com preço pedido, estimativa final e FIPE |
| Oportunidades | Anúncios mais abaixo do valor estimado / da faixa P10 |
| Depreciação | Retenção de valor pela FIPE por marca/carroceria e desvio dos anúncios por idade |
| Notícias | Preços citados na imprensa × estimativa, tabelas de referência e últimas notícias |
| Metodologia | Formulação, métricas e status de cada fonte |

## Personalização

* **Novo atributo:** adicione um bloco em `config/features.yaml` (`label`, `group`, `sign`, `patterns`). Extração, LP,
  ML e dashboards passam a usá-lo automaticamente.
* **Mais marcas/modelos, anos FIPE, orçamento de requisições:** `config/sources.yaml`.
* **Novo classificado:** adicione em `classificados.sites` (o extrator lê JSON-LD/`__NEXT_DATA__`). Para sites que
  exigem JavaScript, exporte CSV e use `data/import/`.
* **Tabelas de referência:** liste URLs em `referencias.tabelas[*].urls`.

## Limitações

* Anúncios têm **preço pedido**, não preço de venda.
* Atributos muito correlacionados (couro, teto solar e ADAS costumam vir juntos nas versões topo) dividem o valor entre
  si; o LP com restrição de sinal pode zerar um deles. Compare LP × ML e os intervalos.
* O LP absoluto (R$) é aditivo: o valor de um item é uma média de mercado; use o filtro por carroceria e a versão %
  para carros de faixas de preço muito diferentes.
* Só recebem valor os atributos com pelo menos `modelo.min_positivos` (30) observações reais marcadas. Com as fontes
  atuais, itens que quase nunca aparecem nas listas de opcionais (câmera de ré, sensores, airbags laterais, ADAS,
  CarPlay, carregador por indução…) ficam de fora até que surja uma fonte que os registre (por exemplo, descrições do
  Mercado Livre com token ou CSV).
* A lista de opcionais é preenchida pelo vendedor e pode estar incompleta: um item ausente nem sempre significa que o
  carro não o tem, o que tende a **subestimar** a prevalência e a dispersar o valor de equipamentos.
* O tipo de vendedor dos marketplaces é **inferido** pelo nome (ver tabela de fontes). Concessionárias cujo nome não
  traz a marca aparecem como revendedor, e lojas pequenas com nome de pessoa como particular.
* Nos marketplaces a coleta lê só as primeiras páginas da busca de cada modelo (amostra, não censo), priorizando a
  ordenação padrão de cada site.
* Seletores/estruturas de sites mudam: se uma fonte parar de retornar dados, veja a aba **Metodologia → Status das
  fontes** e ajuste o coletor correspondente.
