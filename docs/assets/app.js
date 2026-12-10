/* CAR N PARTS — dashboards (ECharts, sem build). Lê os JSON gerados por `python -m carnparts build`. */
"use strict";

// ------------------------------------------------------------------ utilidades
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL", maximumFractionDigits: 0 });
const INT = new Intl.NumberFormat("pt-BR");
const brl = (v) => (v == null || !isFinite(v) ? "—" : BRL.format(v));
const brlK = (v) => (v == null ? "—" : Math.abs(v) >= 1e6 ? `R$ ${(v / 1e6).toLocaleString("pt-BR", { maximumFractionDigits: 2 })} mi`
  : Math.abs(v) >= 1e3 ? `R$ ${(v / 1e3).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil` : BRL.format(v));
const pct = (v, d = 1) => (v == null || !isFinite(v) ? "—" : `${v > 0 ? "+" : ""}${(v * 100).toLocaleString("pt-BR", { maximumFractionDigits: d, minimumFractionDigits: d })}%`);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const median = (a) => { if (!a.length) return null; const s = [...a].sort((x, y) => x - y); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const quant = (s, q) => { const p = (s.length - 1) * q; const lo = Math.floor(p), hi = Math.ceil(p); return s[lo] + (s[hi] - s[lo]) * (p - lo); };
const tryStore = { get(k) { try { return localStorage.getItem(k); } catch { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch { /* sem storage */ } } };

// fontes: cor (slot categórico fixo) + forma (codificação secundária)
const KINDS = ["fabricante", "concessionaria", "revendedor", "particular", "fipe", "referencia", "midia", "nao_informado"];
const KIND_SLOT = { fabricante: "--s1", concessionaria: "--s2", revendedor: "--s3", particular: "--s7", fipe: "--s6", referencia: "--s5", midia: "--s4", nao_informado: "--s8" };
const KIND_SYMBOL = { fabricante: "diamond", concessionaria: "circle", revendedor: "rect", particular: "triangle", fipe: "roundRect", referencia: "pin", midia: "arrow", nao_informado: "circle" };
const LISTING = ["concessionaria", "revendedor", "particular", "nao_informado"];
const kindColor = (k) => css(KIND_SLOT[k] || "--s8");

const S = { view: "overview", charts: {} };

// ------------------------------------------------------------------ carga
async function load() {
  const files = ["meta", "features", "observations", "coef", "summary", "news"];
  const res = await Promise.all(files.map((f) => fetch(`data/${f}.json`, { cache: "no-cache" }).then((r) => { if (!r.ok) throw new Error(`${f}.json: HTTP ${r.status}`); return r.json(); })));
  files.forEach((f, i) => (S[f] = res[i]));
  const c = S.observations.columns, n = c.id.length, keys = Object.keys(c);
  S.obs = new Array(n);
  for (let i = 0; i < n; i++) {
    const o = {};
    for (const k of keys) o[k] = c[k][i];
    o.dev = o.p && o.e ? o.p / o.e - 1 : null;
    S.obs[i] = o;
  }
  S.bkeys = S.observations.bkeys;
  S.byId = new Map(S.obs.map((o) => [o.id, o]));
}

const KL = (k) => (S.meta.kind_labels || {})[k] || k;
const CL = (v) => (S.meta.cat_labels || {})[v] || v;
const obsF = () => S.obs;

// ------------------------------------------------------------------ ECharts base
function chart(id) {
  const el = document.getElementById(id);
  if (S.charts[id]) return S.charts[id];
  const c = echarts.init(el, null, { renderer: "canvas" });
  S.charts[id] = c;
  return c;
}
function base(extra = {}) {
  const t2 = css("--text-secondary"), grid = css("--grid");
  return {
    animationDuration: 400,
    textStyle: { fontFamily: "Inter, system-ui, sans-serif", color: t2 },
    grid: { left: 10, right: 24, top: 30, bottom: 30, containLabel: true },
    tooltip: {
      backgroundColor: css("--surface-1"), borderColor: css("--border"), textStyle: { color: css("--text-primary"), fontSize: 12.5 },
      extraCssText: "box-shadow:0 4px 18px rgba(0,0,0,.12);border-radius:8px;",
    },
    legend: { textStyle: { color: t2 }, icon: "roundRect", itemWidth: 10, itemHeight: 10, top: 0 },
    _axis: { axisLine: { lineStyle: { color: grid } }, axisTick: { show: false }, splitLine: { lineStyle: { color: grid } }, axisLabel: { color: t2 } },
    ...extra,
  };
}
const axis = (o = {}) => ({ axisLine: { lineStyle: { color: css("--grid") } }, axisTick: { show: false }, splitLine: { lineStyle: { color: css("--grid") } }, nameTextStyle: { color: css("--text-secondary") }, ...o,
  axisLabel: { color: css("--text-secondary"), hideOverlap: true, ...(o.axisLabel || {}) } });
function set(id, opt) { const b = base(); delete b._axis; chart(id).setOption({ ...b, ...opt }, true); }

// ------------------------------------------------------------------ navegação
function show(view) {
  S.view = view;
  $$(".tab").forEach((t) => t.setAttribute("aria-selected", t.dataset.view === view));
  $$("section.view").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
  render(view);
  tryStore.set("cnp-view", view);
  history.replaceState(null, "", `#${view}`);
}
const RENDER = {};
function render(view) {
  RENDER[view]?.();
  requestAnimationFrame(() => Object.values(S.charts).forEach((c) => c.resize()));
}
function rerenderAll() {
  Object.values(S.charts).forEach((c) => c.dispose());
  S.charts = {};
  render(S.view);
}

// ------------------------------------------------------------------ helpers de UI
function fillSelect(sel, opts, value, allLabel) {
  const el = typeof sel === "string" ? $(sel) : sel;
  el.innerHTML = (allLabel ? `<option value="">${esc(allLabel)}</option>` : "") + opts.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
  if (value != null) el.value = value;
}
function segControl(id, onChange) {
  $$(`#${id} button`).forEach((b) => b.addEventListener("click", () => {
    $$(`#${id} button`).forEach((x) => x.setAttribute("aria-pressed", x === b));
    onChange(b.dataset.v);
  }));
  return () => $(`#${id} button[aria-pressed="true"]`).dataset.v;
}
function table(el, cols, rows, opts = {}) {
  const state = el._sort || { k: opts.sort, dir: opts.dir || -1 };
  const sorted = state.k ? [...rows].sort((a, b) => { const x = a[state.k], y = b[state.k]; return (x == null) - (y == null) || (x > y ? 1 : x < y ? -1 : 0) * state.dir; }) : rows;
  const lim = opts.limit ? sorted.slice(0, opts.limit) : sorted;
  el.innerHTML = `<div class="table-wrap"><table><thead><tr>${cols.map((c) => `<th class="${c.r ? "r" : ""}" data-k="${c.k}">${esc(c.l)}${state.k === c.k ? (state.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr></thead><tbody>${lim.map((r) => `<tr>${cols.map((c) => `<td class="${c.r ? "r" : ""}">${c.f ? c.f(r[c.k], r) : esc(r[c.k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  $$("th", el).forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.k;
    el._sort = { k, dir: state.k === k ? -state.dir : -1 };
    table(el, cols, rows, opts);
  }));
}
// barras horizontais com IC: haste + rótulo depois do fim da haste (não cruza o texto)
function ciSeries(rows, fmt) {
  // rows: [{v, lo, hi}] na mesma ordem das categorias
  return { type: "custom", silent: true, z: 5, encode: { x: [1, 2, 3], y: 0 }, data: rows.map((r, i) => [i, r.v ?? 0, r.lo ?? r.v ?? 0, r.hi ?? r.v ?? 0]),
    renderItem: (p, api) => {
      const i = api.value(0), v = api.value(1), lo = api.value(2), hi = api.value(3);
      const y = api.coord([0, i])[1];
      const a = api.coord([lo, i])[0], b = api.coord([hi, i])[0], z = api.coord([0, i])[0], e = api.coord([v, i])[0];
      const st = { stroke: css("--text-primary"), lineWidth: 1.2, opacity: .5 };
      const kids = [];
      if (Math.abs(b - a) > 1) kids.push({ type: "line", shape: { x1: a, y1: y, x2: b, y2: y }, style: st },
        { type: "line", shape: { x1: a, y1: y - 4, x2: a, y2: y + 4 }, style: st }, { type: "line", shape: { x1: b, y1: y - 4, x2: b, y2: y + 4 }, style: st });
      const right = v >= 0;
      const x = right ? Math.max(b, e, z) + 6 : Math.min(a, e, z) - 6;
      kids.push({ type: "text", x, y, style: { text: fmt(v), fill: css("--text-secondary"), font: "11px Inter, system-ui, sans-serif", align: right ? "left" : "right", verticalAlign: "middle" } });
      return { type: "group", children: kids };
    } };
}
const devBadge = (d) => d == null ? "—" : `<span class="badge ${d <= -0.08 ? "good" : d >= 0.08 ? "bad" : "neutral"}">${pct(d)}</span>`;

// ================================================================== VISÃO GERAL
RENDER.overview = () => {
  const m = S.meta, cnt = m.counts || {};
  const kp = [
    ["Observações de preço", INT.format(Object.values(cnt).reduce((a, b) => a + b, 0)), `${m.brands} marcas · ${m.models} modelos`],
    ["Anúncios", INT.format(m.listings_real), "concessionárias, revendas, particulares"],
    ["Versões 0 km", INT.format(cnt.fabricante || 0), "preço sugerido da fabricante"],
    ["Preços FIPE", INT.format(cnt.fipe || 0), m.fipe_ref ? `ref. ${m.fipe_ref}` : ""],
    ["Referências e mídia", INT.format((cnt.referencia || 0) + (cnt.midia || 0)), "Quatro Rodas, Autoesporte…"],
    ["Erro mediano do modelo", pct(m.metrics.ensemble.mdape).replace("+", ""), `${pct(m.metrics.ensemble.within_10pct, 0).replace("+", "")} das estimativas a ±10%`],
  ];
  $("#kpis").innerHTML = kp.map(([l, v, d]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${esc(d)}</div></div>`).join("");

  // boxplot por fonte
  const by = {};
  obsF().forEach((o) => { if (o.dev != null) (by[o.k] ||= []).push(o.dev); });
  const kinds = KINDS.filter((k) => (by[k] || []).length >= 3);
  const data = kinds.map((k) => { const s = by[k].sort((a, b) => a - b); return [quant(s, .05), quant(s, .25), quant(s, .5), quant(s, .75), quant(s, .95)]; });
  set("chOverviewBox", {
    grid: { left: 10, right: 30, top: 10, bottom: 30, containLabel: true },
    tooltip: { trigger: "item", formatter: (p) => { const [, a, b, c, d, e] = p.value; return `<b>${KL(kinds[p.dataIndex])}</b> · ${INT.format(by[kinds[p.dataIndex]].length)} obs.<br>P5 ${pct(a)} · Q1 ${pct(b)}<br><b>Mediana ${pct(c)}</b><br>Q3 ${pct(d)} · P95 ${pct(e)}`; } },
    xAxis: axis({ type: "value", axisLabel: { formatter: (v) => pct(v, 0), color: css("--text-secondary") } }),
    yAxis: axis({ type: "category", data: kinds.map(KL), inverse: true, splitLine: { show: false } }),
    series: [{ type: "boxplot", data, itemStyle: { color: css("--accent-soft"), borderColor: css("--accent"), borderWidth: 1.5 }, boxWidth: [8, 22],
      markLine: { symbol: "none", silent: true, lineStyle: { color: css("--text-tertiary"), type: "dashed" }, data: [{ xAxis: 0 }], label: { formatter: "estimado", color: css("--text-tertiary") } } }],
  });

  const mixK = KINDS.filter((k) => cnt[k]);
  set("chOverviewMix", {
    grid: { left: 10, right: 50, top: 10, bottom: 10, containLabel: true },
    tooltip: { trigger: "item", formatter: (p) => `${p.name}: <b>${INT.format(p.value)}</b>` },
    xAxis: axis({ type: "value", show: false }),
    yAxis: axis({ type: "category", data: mixK.map(KL), inverse: true, splitLine: { show: false } }),
    series: [{ type: "bar", data: mixK.map((k) => cnt[k]), barWidth: 16, itemStyle: { color: css("--accent"), borderRadius: [0, 4, 4, 0] },
      label: { show: true, position: "right", color: css("--text-secondary"), formatter: (p) => INT.format(p.value) } }],
  });

  const g = S.features.lp_abs.global.coef, meta = S.features.meta;
  const top = Object.entries(g).filter(([c]) => meta[c]?.kind === "binary").sort((a, b) => b[1].v - a[1].v).slice(0, 10);
  set("chOverviewTop", {
    grid: { left: 10, right: 70, top: 10, bottom: 10, containLabel: true },
    tooltip: { trigger: "item", formatter: (p) => { const r = top[p.dataIndex][1]; return `<b>${p.name}</b><br>${brl(r.v)}<br><span style="color:${css("--text-secondary")}">IC 90%: ${brl(r.lo)} a ${brl(r.hi)}</span>`; } },
    xAxis: axis({ type: "value", show: false }),
    yAxis: axis({ type: "category", data: top.map(([c]) => meta[c]?.label || c), inverse: true, splitLine: { show: false } }),
    series: [{ type: "bar", data: top.map(([, r]) => r.v), barWidth: 14, itemStyle: { color: css("--s1"), borderRadius: [0, 4, 4, 0] },
      label: { show: true, position: "right", color: css("--text-secondary"), formatter: (p) => brlK(p.value) } }],
  });

  const mt = m.metrics, w = m.ensemble_weights || {};
  const rows = [
    { m: "Programação linear (log, mediana)", ...mt.lp_log, w: w.lp_log },
    { m: "Gradient Boosting (ML)", ...mt.gbm, w: w.gbm },
    { m: "Ensemble final (LP + ML)", ...mt.ensemble, w: 1 },
  ];
  table($("#metricsTable"), [
    { k: "m", l: "Modelo" },
    { k: "mdape", l: "Erro mediano", r: 1, f: (v) => pct(v).replace("+", "") },
    { k: "mape", l: "Erro médio", r: 1, f: (v) => pct(v).replace("+", "") },
    { k: "within_10pct", l: "Dentro de ±10%", r: 1, f: (v) => pct(v, 0).replace("+", "") },
    { k: "r2_log", l: "R² (log)", r: 1, f: (v) => v?.toFixed(3) },
    { k: "w", l: "Peso no ensemble", r: 1, f: (v) => (v == null ? "—" : `${Math.round(v * 100)}%`) },
  ], rows);
  $("#metricsTable").insertAdjacentHTML("beforeend", `<p class="legend-note">Validação cruzada ${5}-fold em ${INT.format(mt.ensemble.n)} observações de treino (fabricante, anúncios e FIPE). O LP absoluto (R$) tem erro absoluto mediano de ${brl(mt.lp_abs_mae)} — ele existe para medir o valor de cada atributo, não para estimar preços de carros de luxo.</p>`);
};

// ================================================================== ATRIBUTOS
let featModel = null;
RENDER.features = () => {
  if (!featModel) {
    featModel = segControl("featModel", () => RENDER.features());
    const segs = S.features.lp_abs.segments;
    fillSelect("#featSegment", [["", "Todos (modelo global)"], ...Object.keys(segs).map((s) => [s, `${CL(s)} (${INT.format(segs[s].n)} obs.)`])]);
    const groups = [...new Set(Object.values(S.features.meta).filter((m) => m.kind !== "categorical").map((m) => m.group))];
    fillSelect("#featGroup", groups.map((g) => [g, g]), "", "Todos os grupos");
    $("#featSegment").onchange = $("#featGroup").onchange = () => RENDER.features();
    $("#featTableBtn").onclick = () => { const t = $("#featTable"); t.hidden = !t.hidden; $("#chFeatures").hidden = !t.hidden; $("#featTableBtn").textContent = t.hidden ? "Ver tabela" : "Ver gráfico"; if (t.hidden) chart("chFeatures").resize(); };
    $("#featPick").onchange = () => renderFeatSeg($("#featPick").value);
  }
  const model = featModel(), seg = $("#featSegment").value, grp = $("#featGroup").value;
  const F = S.features, meta = F.meta;
  const lpTab = seg ? F.lp_abs.segments[seg].coef : F.lp_abs.global.coef;
  let cols = Object.keys(meta).filter((c) => meta[c].kind === "numeric" || meta[c].kind === "binary").filter((c) => !grp || meta[c].group === grp);
  cols = cols.filter((c) => (model === "lp_abs" ? lpTab[c] : model === "lp_log" ? F.lp_log[c] : model === "gbm" ? F.gbm[c] : lpTab[c] || F.gbm[c]));
  const val = (c) => (model === "lp_abs" || model === "both" ? lpTab[c]?.v : model === "lp_log" ? F.lp_log[c]?.pct : F.gbm[c]?.rs) ?? 0;
  cols.sort((a, b) => val(b) - val(a));
  const labels = cols.map((c) => meta[c].label + (meta[c].unit ? ` (por ${meta[c].unit})` : ""));
  const isPct = model === "lp_log";
  const fmt = (v) => (isPct ? pct(v) : brlK(v));
  const titles = {
    lp_abs: ["Valor independente de cada atributo — Programação Linear (R$)", `Regressão quantílica (mediana) com restrições de sinal${seg ? ` · segmento ${CL(seg)}` : " · todos os segmentos"}. Hastes = IC 90% por bootstrap.`],
    lp_log: ["Efeito percentual de cada atributo — LP sobre ln(preço)", "Quanto o atributo multiplica o preço, mantendo o resto constante."],
    gbm: ["Valor de cada atributo — Machine Learning (contrafactual)", "Média de [preço previsto COM o item − SEM o item] no Gradient Boosting."],
    both: ["Programação Linear × Machine Learning", "Quando os dois métodos concordam, a estimativa é mais confiável."],
  };
  $("#featTitle").textContent = titles[model][0];
  $("#featSub").textContent = titles[model][1];
  const pos = css("--s1"), neg = css("--s8");
  const series = [];
  if (model === "both") {
    series.push({ name: "Programação Linear", type: "scatter", symbol: "circle", symbolSize: 10, data: cols.map((c) => lpTab[c]?.v ?? null), itemStyle: { color: css("--s1"), borderColor: css("--surface-1"), borderWidth: 2 } });
    series.push({ name: "Machine Learning", type: "scatter", symbol: "diamond", symbolSize: 11, data: cols.map((c) => F.gbm[c]?.rs ?? null), itemStyle: { color: css("--s2"), borderColor: css("--surface-1"), borderWidth: 2 } });
    series.push({ type: "custom", silent: true, z: 1, encode: { x: [1, 2], y: 0 }, data: cols.map((c, i) => [i, lpTab[c]?.v ?? 0, F.gbm[c]?.rs ?? 0]),
      renderItem: (p, api) => { const a = api.coord([api.value(1), api.value(0)]), b = api.coord([api.value(2), api.value(0)]); return { type: "line", shape: { x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, style: { stroke: css("--text-tertiary"), lineWidth: 2, opacity: .5 } }; } });
  } else {
    series.push({ type: "bar", barWidth: 12, data: cols.map((c) => ({ value: val(c), itemStyle: { color: val(c) >= 0 ? pos : neg, borderRadius: val(c) >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4] } })) });
    series.push(ciSeries(cols.map((c) => (model === "lp_abs" ? { v: val(c), lo: lpTab[c]?.lo, hi: lpTab[c]?.hi } : { v: val(c) })), fmt));
  }
  set("chFeatures", {
    legend: model === "both" ? { top: 0, textStyle: { color: css("--text-secondary") } } : { show: false },
    grid: { left: 10, right: 80, top: model === "both" ? 30 : 10, bottom: 20, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: (ps) => {
      const c = cols[ps[0].dataIndex], m = meta[c];
      const r = lpTab[c] || {};
      return `<b>${esc(labels[ps[0].dataIndex])}</b><br><span style="color:${css("--text-secondary")}">${m.group} · presente em ${F.prevalence[c] != null ? pct(F.prevalence[c], 0).replace("+", "") : "—"} das obs.</span><br>
        LP (R$): <b>${brl(r.v)}</b>${r.lo != null ? ` <span style="color:${css("--text-secondary")}">[${brl(r.lo)} ; ${brl(r.hi)}]</span>` : ""}<br>
        LP (log): ${pct(F.lp_log[c]?.pct)} ≈ ${brl(F.lp_log[c]?.rs)}<br>ML (contrafactual): ${brl(F.gbm[c]?.rs)}`; } },
    xAxis: axis({ type: "value", axisLabel: { color: css("--text-secondary"), formatter: (v) => (isPct ? pct(v, 0) : brlK(v)) } }),
    yAxis: axis({ type: "category", data: labels, inverse: true, splitLine: { show: false }, axisLabel: { color: css("--text-primary"), width: 200, overflow: "truncate" } }),
    series,
  });
  chart("chFeatures").off("click");
  chart("chFeatures").on("click", (p) => { if (cols[p.dataIndex]) { $("#featPick").value = cols[p.dataIndex]; renderFeatSeg(cols[p.dataIndex]); } });

  const rows = cols.map((c) => ({ c, l: meta[c].label, g: meta[c].group, v: lpTab[c]?.v, lo: lpTab[c]?.lo, hi: lpTab[c]?.hi, pc: F.lp_log[c]?.pct, ml: F.gbm[c]?.rs, pr: F.prevalence[c], imp: F.importance[c] }));
  table($("#featTable"), [
    { k: "l", l: "Atributo" }, { k: "g", l: "Grupo" },
    { k: "v", l: "LP (R$)", r: 1, f: brl }, { k: "lo", l: "IC 5%", r: 1, f: brl }, { k: "hi", l: "IC 95%", r: 1, f: brl },
    { k: "pc", l: "LP (%)", r: 1, f: (v) => pct(v) }, { k: "ml", l: "ML (R$)", r: 1, f: brl },
    { k: "pr", l: "Prevalência", r: 1, f: (v) => (v == null ? "—" : `${Math.round(v * 100)}%`) },
    { k: "imp", l: "Importância ML", r: 1, f: (v) => (v == null ? "—" : v.toFixed(4)) },
  ], rows, { sort: "v" });

  fillSelect("#featPick", cols.map((c) => [c, meta[c].label]), $("#featPick").value && cols.includes($("#featPick").value) ? $("#featPick").value : cols.find((c) => meta[c].kind === "binary"));
  renderFeatSeg($("#featPick").value);
  renderCategorical();
};

function renderFeatSeg(c) {
  const F = S.features;
  const entries = [["Global", F.lp_abs.global.coef[c]], ...Object.entries(F.lp_abs.segments).map(([s, m]) => [CL(s), m.coef[c]])].filter(([, r]) => r);
  set("chFeatSeg", {
    grid: { left: 10, right: 70, top: 10, bottom: 10, containLabel: true },
    tooltip: { trigger: "item", formatter: (p) => { const r = entries[p.dataIndex]?.[1]; return r ? `<b>${p.name}</b>: ${brl(r.v)}<br>IC 90%: ${brl(r.lo)} a ${brl(r.hi)}` : ""; } },
    xAxis: axis({ type: "value", axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    yAxis: axis({ type: "category", data: entries.map(([s]) => s), inverse: true, splitLine: { show: false } }),
    series: [
      { type: "bar", barWidth: 14, data: entries.map(([s, r], i) => ({ value: r.v, itemStyle: { color: i === 0 ? css("--text-tertiary") : css("--s1"), borderRadius: r.v >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4] } })) },
      ciSeries(entries.map(([, r]) => r), brlK),
    ],
  });
  const tiers = S.summary.prevalence_by_tier || {};
  const t = ["entrada", "intermediario", "topo"].filter((x) => tiers[x]?.[c] != null).map((x) => `${CL(x)}: ${Math.round(tiers[x][c] * 100)}%`);
  $("#featPrev").textContent = t.length ? `Presença do item nos anúncios por acabamento — ${t.join(" · ")}` : "";
}

function renderCategorical() {
  const F = S.features, g = F.lp_abs.global.coef, meta = F.meta;
  const cols = Object.keys(g).filter((c) => c.includes("=")).sort((a, b) => a.split("=")[0].localeCompare(b.split("=")[0]) || g[b].v - g[a].v);
  const refs = F.references || {};
  set("chCategorical", {
    legend: { top: 0, textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 70, top: 30, bottom: 20, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: (ps) => { const c = cols[ps[0].dataIndex], v = c.split("="); return `<b>${esc(meta[c]?.label || c)}</b><br>vs. referência: ${esc(CL(refs[v[0]]) || refs[v[0]])}<br>LP: <b>${brl(g[c].v)}</b> [${brl(g[c].lo)} ; ${brl(g[c].hi)}]<br>ML: ${brl(F.gbm[c]?.rs)}`; } },
    xAxis: axis({ type: "value", axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    yAxis: axis({ type: "category", data: cols.map((c) => meta[c]?.label || c), inverse: true, splitLine: { show: false }, axisLabel: { color: css("--text-primary"), fontSize: 11 } }),
    series: [
      { name: "Programação Linear (R$)", type: "bar", barWidth: 9, data: cols.map((c) => ({ value: g[c].v, itemStyle: { color: g[c].v >= 0 ? css("--s1") : css("--s8"), borderRadius: 3 } })) },
      { name: "Machine Learning (R$)", type: "scatter", symbol: "diamond", symbolSize: 9, data: cols.map((c) => F.gbm[c]?.rs ?? null), itemStyle: { color: css("--s2"), borderColor: css("--surface-1"), borderWidth: 1.5 } },
    ],
  });
}

// ================================================================== COBRADO x ESTIMADO
let cmpInit = false;
const cmpOn = new Set(["fabricante", "concessionaria", "revendedor", "particular", "fipe"]);
RENDER.compare = () => {
  const all = obsF().filter((o) => o.dev != null);
  if (!cmpInit) {
    cmpInit = true;
    const brands = [...new Set(S.obs.map((o) => o.b))].sort();
    fillSelect("#cmpBrand", brands.map((b) => [b, b]), "", "Todas");
    fillSelect("#cmpBody", [...new Set(S.obs.map((o) => o.c))].sort().map((c) => [c, CL(c)]), "", "Todas");
    $("#cmpBrand").onchange = $("#cmpBody").onchange = () => RENDER.compare();
    $("#dumbSort").onchange = () => RENDER.compare();
  }
  const present = KINDS.filter((k) => all.some((o) => o.k === k));
  $("#cmpKinds").innerHTML = present.map((k) => `<button class="chip" data-k="${k}" aria-pressed="${cmpOn.has(k)}"><span class="sw" style="background:${kindColor(k)}"></span>${KL(k)}</button>`).join("");
  $$("#cmpKinds .chip").forEach((b) => b.onclick = () => { cmpOn.has(b.dataset.k) ? cmpOn.delete(b.dataset.k) : cmpOn.add(b.dataset.k); RENDER.compare(); });
  const br = $("#cmpBrand").value, bd = $("#cmpBody").value;
  const d = all.filter((o) => (!br || o.b === br) && (!bd || o.c === bd));

  // dispersão
  const kinds = present.filter((k) => cmpOn.has(k));
  let mn = Infinity, mx = 0;
  const series = kinds.map((k) => {
    let pts = d.filter((o) => o.k === k);
    if (pts.length > 3000) pts = pts.filter((_, i) => i % Math.ceil(pts.length / 3000) === 0);
    pts.forEach((o) => { mn = Math.min(mn, o.e, o.p); mx = Math.max(mx, o.e, o.p); });
    return { name: KL(k), type: "scatter", symbol: KIND_SYMBOL[k], symbolSize: k === "fabricante" ? 9 : 7, large: pts.length > 2000,
      itemStyle: { color: kindColor(k), opacity: .75, borderColor: css("--surface-1"), borderWidth: .8 },
      data: pts.map((o) => [o.e, o.p, o.id]) };
  });
  if (isFinite(mn)) {
    const line = (f, dash, name) => ({ name, type: "line", silent: true, showSymbol: false, data: [[mn, mn * f], [mx, mx * f]], lineStyle: { color: css("--text-tertiary"), width: 1, type: dash }, z: 0, tooltip: { show: false } });
    series.push(line(1, "solid", "preço = estimado"), line(1.1, "dashed", "+10%"), line(0.9, "dashed", "−10%"));
  }
  set("chScatter", {
    legend: { top: 0, data: kinds.map(KL), textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 20, top: 34, bottom: 30, containLabel: true},
    tooltip: { trigger: "item", formatter: (p) => { const o = S.byId.get(p.value?.[2]); if (!o) return ""; return `<b>${esc(o.b)} ${esc(o.m || "")}</b> ${o.y || ""}<br><span style="color:${css("--text-secondary")}">${esc(o.v)}</span><br>${KL(o.k)} · ${esc(o.s)}<br>Preço: <b>${brl(o.p)}</b><br>Estimado: ${brl(o.e)} (${pct(o.dev)})`; } },
    xAxis: axis({ type: "log", name: "valor estimado", nameLocation: "middle", nameGap: 26, axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    yAxis: axis({ type: "log", axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    dataZoom: [{ type: "inside", xAxisIndex: 0 }, { type: "inside", yAxisIndex: 0 }],
    series,
  });
  chart("chScatter").off("click");
  chart("chScatter").on("click", (p) => { const o = S.byId.get(p.value?.[2]); if (o) openExplorer(o); });

  // heatmap marca x fonte
  const cell = {};
  d.forEach((o) => ((cell[o.b] ||= {})[o.k] ||= []).push(o.dev));
  const brandsH = Object.keys(cell).sort((a, b) => Object.values(cell[b]).flat().length - Object.values(cell[a]).flat().length).slice(0, 30);
  const kindsH = KINDS.filter((k) => brandsH.some((b) => cell[b][k]?.length >= 3));
  const hd = [];
  brandsH.forEach((b, i) => kindsH.forEach((k, j) => { const v = cell[b][k]; if (v?.length >= 3) hd.push([j, i, +median(v).toFixed(4), v.length]); }));
  set("chHeat", {
    grid: { left: 10, right: 20, top: 10, bottom: 60, containLabel: true },
    tooltip: { trigger: "item", formatter: (p) => `<b>${esc(brandsH[p.value[1]])}</b> · ${KL(kindsH[p.value[0]])}<br>Desvio mediano: <b>${pct(p.value[2])}</b><br>${INT.format(p.value[3])} observações` },
    xAxis: axis({ type: "category", data: kindsH.map(KL), splitLine: { show: false }, axisLabel: { color: css("--text-secondary"), interval: 0, rotate: 25, fontSize: 11 } }),
    yAxis: axis({ type: "category", data: brandsH, inverse: true, splitLine: { show: false } }),
    visualMap: { type: "continuous", dimension: 2, min: -0.25, max: 0.25, calculable: false, orient: "horizontal", left: "center", bottom: 0, itemWidth: 10, itemHeight: 160,
      text: ["acima", "abaixo"], textStyle: { color: css("--text-secondary") }, formatter: (v) => pct(v, 0),
      inRange: { color: [css("--div-neg"), css("--div-neg-soft"), css("--div-mid"), css("--div-pos-soft"), css("--div-pos")] } },
    series: [{ type: "heatmap", data: hd, itemStyle: { borderColor: css("--surface-1"), borderWidth: 2, borderRadius: 3 },
      label: { show: true, fontSize: 10.5, color: css("--text-primary"), formatter: (p) => pct(p.value[2], 0) } }],
  });

  // dumbbell por modelo
  const mk = {};
  d.forEach((o) => { if (!o.m) return; const key = `${o.b}|${o.m}`; ((mk[key] ||= {})[o.k] ||= []).push(o.dev); });
  let models = Object.entries(mk).map(([key, ks]) => {
    const meds = Object.fromEntries(Object.entries(ks).filter(([, v]) => v.length >= 2).map(([k, v]) => [k, median(v)]));
    const vals = Object.values(meds);
    return { key, label: key.replace("|", " "), meds, n: Object.values(ks).flat().length, spread: vals.length > 1 ? Math.max(...vals) - Math.min(...vals) : 0 };
  }).filter((m) => Object.keys(m.meds).length >= 2);
  const sortBy = $("#dumbSort").value;
  models.sort((a, b) => (sortBy === "name" ? a.label.localeCompare(b.label) : b[sortBy] - a[sortBy]));
  models = models.slice(0, 30);
  const dk = KINDS.filter((k) => models.some((m) => m.meds[k] != null));
  set("chDumbbell", {
    legend: { top: 0, data: dk.map(KL), textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 30, top: 34, bottom: 30, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: (ps) => { const m = models[ps[0].dataIndex]; return `<b>${esc(m.label)}</b><br>${dk.filter((k) => m.meds[k] != null).map((k) => `<span style="color:${kindColor(k)}">●</span> ${KL(k)}: <b>${pct(m.meds[k])}</b>`).join("<br>")}`; } },
    xAxis: axis({ type: "value", axisLabel: { color: css("--text-secondary"), formatter: (v) => pct(v, 0) } }),
    yAxis: axis({ type: "category", data: models.map((m) => m.label), inverse: true, splitLine: { show: false }, axisLabel: { color: css("--text-primary"), fontSize: 11 } }),
    series: [
      { type: "custom", silent: true, z: 1, encode: { x: [1, 2], y: 0 }, data: models.map((m, i) => { const v = Object.values(m.meds); return [i, Math.min(...v), Math.max(...v)]; }),
        renderItem: (p, api) => { const a = api.coord([api.value(1), api.value(0)]), b = api.coord([api.value(2), api.value(0)]); return { type: "line", shape: { x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, style: { stroke: css("--grid"), lineWidth: 4, lineCap: "round" } }; } },
      ...dk.map((k) => ({ name: KL(k), type: "scatter", symbol: KIND_SYMBOL[k], symbolSize: 10, z: 3, data: models.map((m) => m.meds[k] ?? null),
        itemStyle: { color: kindColor(k), borderColor: css("--surface-1"), borderWidth: 1.5 } })),
      { type: "line", silent: true, data: [], markLine: { symbol: "none", silent: true, data: [{ xAxis: 0 }], lineStyle: { color: css("--text-tertiary"), type: "dashed" }, label: { formatter: "= estimado", position: "insideEndTop", color: css("--text-tertiary") } } },
    ],
  });
};

// ================================================================== EXPLORADOR
let exInit = false;
function openExplorer(o) {
  show("explorer");
  $("#exBrand").value = o.b; exModels(); $("#exModel").value = o.m || ""; exObs(); $("#exObs").value = o.id; renderVehicle();
}
function exModels() {
  const b = $("#exBrand").value;
  const cnt = {};
  obsF().forEach((o) => { if (o.b === b && o.m) cnt[o.m] = (cnt[o.m] || 0) + 1; });
  fillSelect("#exModel", Object.keys(cnt).sort().map((m) => [m, `${m} (${cnt[m]})`]), Object.entries(cnt).sort((a, b) => b[1] - a[1])[0]?.[0]);
}
function exObs() {
  const b = $("#exBrand").value, m = $("#exModel").value;
  const order = Object.fromEntries(KINDS.map((k, i) => [k, i]));
  const list = obsF().filter((o) => o.b === b && o.m === m && o.k !== "midia").sort((x, y) => order[x.k] - order[y.k] || (y.y || 0) - (x.y || 0) || x.p - y.p);
  fillSelect("#exObs", list.slice(0, 400).map((o) => [o.id, `${KL(o.k)} · ${o.v || o.m} · ${o.y || ""}${o.k !== "fabricante" && o.km ? ` · ${INT.format(o.km)} km` : ""} · ${brl(o.p)}`]));
}
RENDER.explorer = () => {
  if (!exInit) {
    exInit = true;
    const cnt = {};
    S.obs.forEach((o) => (cnt[o.b] = (cnt[o.b] || 0) + 1));
    const brands = Object.keys(cnt).sort();
    fillSelect("#exBrand", brands.map((b) => [b, b]), Object.entries(cnt).sort((a, b) => b[1] - a[1])[0][0]);
    exModels(); exObs();
    $("#exBrand").onchange = () => { exModels(); exObs(); renderVehicle(); };
    $("#exModel").onchange = () => { exObs(); renderVehicle(); };
    $("#exObs").onchange = renderVehicle;
  }
  renderVehicle();
};

function decompose(o) {
  const C = S.coef, blk = C.segments[o.c] || C.global;
  const fx = {};
  S.bkeys.forEach((k, i) => (fx[k] = +o.fx[i] / 9));
  const num = { idade_anos: o.ag ?? 0, km_10mil: (o.km ?? 0) / 1e4, potencia_10cv: (o.pw ?? 0) / 10 };
  const cat = { brand: o.b, carroceria: o.c, combustivel: o.f, acabamento: o.a };
  const parts = [];
  blk.columns.forEach((col, j) => {
    const kind = blk.kinds[col], b = blk.coef[j];
    let x = 0;
    if (kind === "intercept") x = 1;
    else if (kind === "numeric") x = num[col] ?? 0;
    else if (kind === "binary") x = fx[col] ?? 0;
    else { const [v, lv] = col.split("="); x = cat[v] === lv ? 1 : 0; }
    const val = b * x;
    if (Math.abs(val) < 1) return;
    let lbl = blk.labels[col] || col;
    if (kind === "intercept") lbl = "Base do segmento";
    if (kind === "numeric") lbl += ` (${col === "idade_anos" ? `${x} anos` : col === "km_10mil" ? `${INT.format(Math.round(x * 1e4))} km` : `${Math.round(x * 10)} cv`})`;
    if (kind === "binary" && x < 0.99) lbl += ` (${Math.round(x * 100)}%*)`;
    parts.push({ lbl, val, kind, imputed: kind === "binary" && x < 0.99 });
  });
  return { parts, segment: S.coef.segments[o.c] ? CL(o.c) : "global" };
}

function renderVehicle() {
  const o = S.byId.get(+$("#exObs").value);
  if (!o) { $("#exHead").innerHTML = `<div class="empty">Sem observações para este modelo.</div>`; return; }
  const same = obsF().filter((x) => x.b === o.b && x.m === o.m);
  const fipe = same.filter((x) => x.k === "fipe" && x.y === o.y).map((x) => x.p);
  const fab = same.filter((x) => x.k === "fabricante").map((x) => x.p);
  const { parts, segment } = decompose(o);
  const lpTotal = parts.reduce((a, p) => a + p.val, 0);
  $("#exHead").innerHTML = `
    <div class="vehicle-head"><div><div class="muted small">${KL(o.k)} · ${esc(o.s)}${o.st ? ` · ${esc(o.st)}` : ""}</div>
    <h2>${esc(o.b)} ${esc(o.m || "")} <span class="muted" style="font-weight:500">${esc(o.v)}</span></h2>
    <div class="muted small">${o.y || ""} · ${INT.format(o.km || 0)} km · ${CL(o.c)} · ${CL(o.f)} · acabamento ${CL(o.a)} · ${o.pw || "?"} cv${o.u ? ` · <a href="${esc(o.u)}" target="_blank" rel="noopener">ver fonte ↗</a>` : ""}</div></div></div>
    <div class="pricebox">
      <div><div class="l">Preço observado</div><div class="v">${brl(o.p)}</div></div>
      <div><div class="l">Estimativa final (LP+ML)</div><div class="v">${brl(o.e)}</div><div class="small muted">faixa ${brlK(o.lo)} – ${brlK(o.hi)}</div></div>
      <div><div class="l">Desvio do preço</div><div class="v">${devBadge(o.dev)}</div></div>
      <div><div class="l">FIPE (mesmo ano)</div><div class="v">${fipe.length ? brl(median(fipe)) : "—"}</div></div>
      <div><div class="l">Fabricante 0 km (mediana)</div><div class="v">${fab.length ? brl(median(fab)) : "—"}</div></div>
    </div>`;
  // cascata horizontal
  const order = { intercept: 0, categorical: 1, numeric: 2, binary: 3 };
  parts.sort((a, b) => order[a.kind] - order[b.kind] || Math.abs(b.val) - Math.abs(a.val));
  const small = parts.filter((p) => p.kind === "binary" && Math.abs(p.val) < Math.abs(lpTotal) * 0.012);
  let items = parts.filter((p) => !small.includes(p));
  if (small.length) items.push({ lbl: `Outros ${small.length} itens`, val: small.reduce((a, p) => a + p.val, 0), kind: "binary" });
  let acc = 0;
  const cats = [], baseD = [], up = [], down = [];
  items.forEach((p) => {
    cats.push(p.lbl);
    const start = acc, end = acc + p.val;
    baseD.push(Math.min(start, end)); up.push(p.val >= 0 ? p.val : "-"); down.push(p.val < 0 ? -p.val : "-");
    acc = end;
  });
  cats.push(`= Valor pelo LP (${segment})`); baseD.push(0); up.push("-"); down.push("-");
  const total = Array(cats.length).fill("-"); total[cats.length - 1] = acc;
  const refs = [{ name: "Preço observado", xAxis: o.p, c: css("--s2") }, { name: "Estimativa final", xAxis: o.e, c: css("--s1") }];
  if (fipe.length) refs.push({ name: "FIPE", xAxis: median(fipe), c: css("--s6") });
  set("chWaterfall", {
    legend: { top: 0, data: refs.map((r) => `${r.name}: ${brlK(r.xAxis)}`), icon: "path://M0,4 L14,4 L14,6 L0,6 Z", itemWidth: 16, itemHeight: 6, textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 60, top: 40, bottom: 20, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: (ps) => { const i = ps[0].dataIndex; if (i === cats.length - 1) return `<b>Valor LP</b>: ${brl(acc)}`; const p = items[i]; return `<b>${esc(p.lbl)}</b><br>${p.val >= 0 ? "+" : ""}${brl(p.val)}${p.imputed ? "<br><span style='color:" + css("--text-secondary") + "'>* probabilidade imputada do item (anúncio sem lista de equipamentos)</span>" : ""}`; } },
    xAxis: axis({ type: "value", splitNumber: 4, axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    yAxis: axis({ type: "category", data: cats, inverse: true, splitLine: { show: false }, axisLabel: { color: css("--text-primary"), fontSize: 11, width: 220, overflow: "truncate" } }),
    series: [
      { type: "bar", stack: "w", data: baseD, itemStyle: { color: "transparent" }, silent: true, barWidth: 14 },
      { type: "bar", stack: "w", data: up, itemStyle: { color: css("--s1"), borderRadius: 3 }, label: { show: true, position: "right", fontSize: 10.5, color: css("--text-secondary"), formatter: (p) => `+${brlK(p.value)}` } },
      { type: "bar", stack: "w", data: down, itemStyle: { color: css("--s8"), borderRadius: 3 }, label: { show: true, position: "right", fontSize: 10.5, color: css("--text-secondary"), formatter: (p) => `−${brlK(p.value)}` } },
      { type: "bar", stack: "w", data: total, itemStyle: { color: css("--text-tertiary"), borderRadius: 3 }, label: { show: true, position: "insideRight", color: css("--surface-1"), fontWeight: 600, formatter: (p) => brl(p.value) } },
      // linhas de referência identificadas pela legenda (sem rótulos sobrepostos)
      ...refs.map((r) => ({ name: `${r.name}: ${brlK(r.xAxis)}`, type: "line", data: [], itemStyle: { color: r.c }, lineStyle: { color: r.c, type: "dashed", width: 2 },
        markLine: { symbol: "none", silent: true, label: { show: false }, lineStyle: { color: r.c, width: 2, type: "dashed" }, data: [{ xAxis: r.xAxis }] } })),
    ],
  });

  // observações do modelo: preço x idade
  const kinds = KINDS.filter((k) => same.some((x) => x.k === k && k !== "midia"));
  set("chModelObs", {
    legend: { top: 0, textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 20, top: 34, bottom: 30, containLabel: true },
    tooltip: { trigger: "item", formatter: (p) => { const x = S.byId.get(p.value[2]); return x ? `<b>${esc(x.v)}</b> ${x.y}<br>${KL(x.k)}<br>${brl(x.p)} · est. ${brl(x.e)} (${pct(x.dev)})` : ""; } },
    xAxis: axis({ type: "value", name: "idade (anos)", nameLocation: "middle", nameGap: 24, minInterval: 1 }),
    yAxis: axis({ type: "value", axisLabel: { color: css("--text-secondary"), formatter: brlK }, scale: true }),
    series: kinds.map((k) => ({ name: KL(k), type: "scatter", symbol: KIND_SYMBOL[k], symbolSize: (v) => (v[2] === o.id ? 16 : 8),
      itemStyle: { color: kindColor(k), opacity: .8, borderColor: css("--surface-1"), borderWidth: 1 },
      data: same.filter((x) => x.k === k).map((x) => [(x.ag ?? 0) + (Math.random() - 0.5) * 0.3, x.p, x.id]) })),
  });
  chart("chModelObs").off("click");
  chart("chModelObs").on("click", (p) => { $("#exObs").value = p.value[2]; renderVehicle(); });

  const rows = same.filter((x) => x.k !== "midia").map((x) => ({ ...x, kl: KL(x.k) }));
  table($("#exTable"), [
    { k: "kl", l: "Fonte" }, { k: "v", l: "Versão", f: (v, r) => `${esc(String(v).slice(0, 38))}` },
    { k: "y", l: "Ano", r: 1 }, { k: "km", l: "km", r: 1, f: (v) => INT.format(v || 0) },
    { k: "p", l: "Preço", r: 1, f: brl }, { k: "e", l: "Estimado", r: 1, f: brl }, { k: "dev", l: "Desvio", r: 1, f: devBadge },
  ], rows, { sort: "y", limit: 150 });
}

// ================================================================== OPORTUNIDADES
let dlInit = false;
RENDER.deals = () => {
  if (!dlInit) {
    dlInit = true;
    fillSelect("#dlBrand", [...new Set(S.obs.map((o) => o.b))].sort().map((b) => [b, b]), "", "Todas");
    fillSelect("#dlBody", [...new Set(S.obs.map((o) => o.c))].sort().map((c) => [c, CL(c)]), "", "Todas");
    fillSelect("#dlKind", LISTING.map((k) => [k, KL(k)]), "", "Todos");
    ["#dlBrand", "#dlBody", "#dlKind", "#dlMax", "#dlYear", "#dlSearch"].forEach((s) => ($(s).oninput = () => RENDER.deals()));
  }
  const b = $("#dlBrand").value, c = $("#dlBody").value, k = $("#dlKind").value, mx = +$("#dlMax").value || Infinity, yr = +$("#dlYear").value || 0;
  const q = $("#dlSearch").value.trim().toLowerCase();
  const rows = obsF().filter((o) => LISTING.includes(o.k) && o.dev != null && (!b || o.b === b) && (!c || o.c === c) && (!k || o.k === k) && o.p <= mx && (o.y || 0) >= yr
    && (!q || `${o.b} ${o.m} ${o.v}`.toLowerCase().includes(q))).sort((x, y) => x.dev - y.dev);
  $("#dlCount").textContent = `${INT.format(rows.length)} anúncios`;
  table($("#dlTable"), [
    { k: "dev", l: "Desvio", r: 1, f: (v, r) => `${devBadge(v)}${r.p < r.lo ? ' <span class="badge good">abaixo da faixa</span>' : ""}` },
    { k: "b", l: "Veículo", f: (v, r) => `<b>${esc(v)} ${esc(r.m || "")}</b> <span class="muted">${esc(String(r.v).slice(0, 40))}</span>` },
    { k: "y", l: "Ano", r: 1 }, { k: "km", l: "km", r: 1, f: (v) => INT.format(v || 0) },
    { k: "k", l: "Vendedor", f: KL }, { k: "st", l: "UF", f: (v) => esc(v || "—") },
    { k: "p", l: "Preço", r: 1, f: brl }, { k: "e", l: "Estimado", r: 1, f: brl },
    { k: "lo", l: "Faixa justa", r: 1, f: (v, r) => `${brlK(r.lo)} – ${brlK(r.hi)}` },
    { k: "u", l: "", f: (v, r) => `<a href="#" data-id="${r.id}" class="open-ex">decompor</a>${v ? ` · <a href="${esc(v)}" target="_blank" rel="noopener">anúncio ↗</a>` : ""}` },
  ], rows, { limit: 300 });
  $$("#dlTable .open-ex").forEach((a) => a.onclick = (e) => { e.preventDefault(); openExplorer(S.byId.get(+a.dataset.id)); });
};

// ================================================================== DEPRECIAÇÃO
let depGroup = null;
const depSel = { brand: new Map(), body: new Map() };
RENDER.depreciation = () => {
  if (!depGroup) depGroup = segControl("depGroup", () => RENDER.depreciation());
  const g = depGroup(), curves = (S.summary.depreciation || {})[g] || {};
  const names = Object.keys(curves).sort((a, b) => Object.keys(curves[b]).length - Object.keys(curves[a]).length || a.localeCompare(b));
  const sel = depSel[g];
  const slots = ["--s1", "--s2", "--s3", "--s4", "--s5", "--s6", "--s7", "--s8"];
  if (!sel.size) names.slice(0, 6).forEach((n, i) => sel.set(n, slots[i]));
  const label = (n) => (g === "body" ? CL(n) : n);
  $("#depChips").innerHTML = names.map((n) => `<button class="chip" data-n="${esc(n)}" aria-pressed="${sel.has(n)}">${sel.has(n) ? `<span class="sw" style="background:${css(sel.get(n))}"></span>` : ""}${esc(label(n))}</button>`).join("");
  $$("#depChips .chip").forEach((b) => b.onclick = () => {
    const n = b.dataset.n;
    if (sel.has(n)) sel.delete(n);
    else if (sel.size < 8) sel.set(n, slots.find((s) => ![...sel.values()].includes(s)));
    RENDER.depreciation();
  });
  const ages = [...Array(13).keys()];
  set("chDep", {
    legend: { top: 0, textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 30, top: 34, bottom: 30, containLabel: true },
    tooltip: { trigger: "axis", valueFormatter: (v) => (v == null ? "—" : `${(v * 100).toFixed(0)}%`) },
    xAxis: axis({ type: "category", data: ages, name: "idade (anos)", nameLocation: "middle", nameGap: 24, boundaryGap: false, splitLine: { show: false } }),
    yAxis: axis({ type: "value", min: 0.2, max: 1, axisLabel: { color: css("--text-secondary"), formatter: (v) => `${Math.round(v * 100)}%` } }),
    series: [...sel.entries()].filter(([n]) => curves[n]).map(([n, s]) => ({ name: label(n), type: "line", smooth: 0.25, symbolSize: 6, connectNulls: true,
      lineStyle: { width: 2, color: css(s) }, itemStyle: { color: css(s) }, data: ages.map((a) => curves[n][a] ?? null),
      endLabel: { show: sel.size <= 4, formatter: "{a}", color: css("--text-primary"), fontSize: 11 } })),
  });
  const dba = (S.summary.dev_by_age || []).filter((r) => r.n);
  const kk = LISTING.filter((k) => dba.some((r) => r.k === k));
  set("chDevAge", {
    legend: { top: 0, textStyle: { color: css("--text-secondary") } },
    grid: { left: 10, right: 30, top: 34, bottom: 30, containLabel: true },
    tooltip: { trigger: "axis", valueFormatter: (v) => pct(v) },
    xAxis: axis({ type: "category", data: ages, name: "idade (anos)", nameLocation: "middle", nameGap: 24, boundaryGap: false, splitLine: { show: false } }),
    yAxis: axis({ type: "value", axisLabel: { color: css("--text-secondary"), formatter: (v) => pct(v, 0) } }),
    series: kk.map((k) => ({ name: KL(k), type: "line", symbol: KIND_SYMBOL[k], symbolSize: 7, lineStyle: { width: 2, color: kindColor(k) }, itemStyle: { color: kindColor(k) }, connectNulls: true,
      data: ages.map((a) => dba.find((r) => r.k === k && r.age === a)?.med ?? null),
      markLine: k === kk[0] ? { symbol: "none", silent: true, data: [{ yAxis: 0 }], lineStyle: { color: css("--text-tertiary"), type: "dashed" }, label: { show: false } } : undefined })),
  });
};

// ================================================================== NOTÍCIAS
RENDER.news = () => {
  const ms = S.obs.filter((o) => o.k === "midia" && o.e);
  let mn = Infinity, mx = 0;
  ms.forEach((o) => { mn = Math.min(mn, o.e, o.p); mx = Math.max(mx, o.e, o.p); });
  set("chNews", {
    grid: { left: 10, right: 20, top: 20, bottom: 30, containLabel: true},
    tooltip: { trigger: "item", formatter: (p) => { const o = S.byId.get(p.value?.[2]); return o ? `<b>${esc(o.b)} ${esc(o.m)}</b> · ${esc(o.s)}<br>Citado: <b>${brl(o.p)}</b><br>Estimado (versão mais próxima): ${brl(o.e)} (${pct(o.dev)})` : ""; } },
    xAxis: axis({ type: "log", name: "valor estimado", nameLocation: "middle", nameGap: 24, axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    yAxis: axis({ type: "log", axisLabel: { color: css("--text-secondary"), formatter: brlK } }),
    series: [{ type: "scatter", symbol: KIND_SYMBOL.midia, symbolSize: 10, itemStyle: { color: kindColor("midia"), borderColor: css("--surface-1"), borderWidth: 1 }, data: ms.map((o) => [o.e, o.p, o.id]) },
      ...(isFinite(mn) ? [{ type: "line", silent: true, showSymbol: false, data: [[mn, mn], [mx, mx]], lineStyle: { color: css("--text-tertiary"), width: 1 }, tooltip: { show: false } }] : [])],
  });
  if (!ms.length) chart("chNews").setOption({ graphic: { type: "text", left: "center", top: "middle", style: { text: "Sem menções de preço coletadas ainda", fill: css("--text-secondary") } } });
  const refs = S.obs.filter((o) => o.k === "referencia");
  if (refs.length) {
    table($("#refTable"), [
      { k: "s", l: "Fonte" }, { k: "m", l: "Modelo", f: (v, r) => `${esc(r.b)} ${esc(v)}` },
      { k: "p", l: "Preço", r: 1, f: brl }, { k: "e", l: "Estimado", r: 1, f: brl }, { k: "dev", l: "Desvio", r: 1, f: devBadge },
      { k: "u", l: "", f: (v) => (v ? `<a href="${esc(v)}" target="_blank" rel="noopener">↗</a>` : "") },
    ], refs, { sort: "p", limit: 200 });
  } else $("#refTable").innerHTML = `<div class="empty small">Nenhuma tabela de referência coletada. Configure URLs em <code>config/sources.yaml → referencias</code>.</div>`;
  const arts = S.news.articles || [];
  $("#newsList").innerHTML = arts.slice(0, 60).map((a) => `<div class="news-item"><div class="src">${esc(a.l)} · ${a.d ? new Date(a.d).toLocaleDateString("pt-BR") : ""}</div>
    <div class="tt"><a href="${esc(a.u)}" target="_blank" rel="noopener">${esc(a.t)}</a></div><div class="small muted">${esc(a.s)}</div>
    ${a.mentions.length ? `<div class="ments">${a.mentions.map((m) => `<span class="badge neutral">${esc(m.b)} ${esc(m.m)}: ${brlK(m.p)} ${m.dev != null ? `(${pct(m.dev, 0)} vs. estimado)` : ""}</span>`).join("")}</div>` : ""}</div>`).join("") || `<div class="empty">Sem notícias.</div>`;
};

// ================================================================== METODOLOGIA
RENDER.method = () => {
  const m = S.meta, w = m.ensemble_weights || {};
  $("#methodText").innerHTML = `
  <h2>Como os números são calculados</h2>
  <p><b>1. Coleta.</b> Um pipeline em Python (pasta <code>carnparts/</code>) coleta: preços sugeridos e fichas técnicas de versões 0 km;
  a <b>Tabela FIPE</b> oficial (${esc(m.fipe_ref || "—")}); anúncios de concessionárias, revendedores e particulares (páginas de busca da NaPista, Mobiauto e Chaves na Mão,
  com a lista de opcionais das páginas de anúncio do Chaves na Mão; opcionalmente API do Mercado Livre e CSV). O tipo de vendedor é inferido pelo nome
  da loja (concessionária quando traz a marca ou "concessionária"; revendedor quando é loja identificada ou tem vários anúncios; particular nos demais casos); tabelas de preço de referência (Quatro Rodas, Autoesporte, KBB/Molicar quando disponível)
  e preços citados em notícias (Quatro Rodas, Autoesporte, Motor1, AutoPapo, Notícias Automotivas). Tudo vai para um banco SQLite. A coleta respeita
  o <i>robots.txt</i>, limita a frequência de acesso e usa cache.</p>
  <p><b>2. Cruzamento e atributos.</b> Cada preço é ligado à versão de catálogo mais parecida (mesma marca/modelo + similaridade textual da versão),
  herdando potência, carroceria, combustível e nível de acabamento. ${S.bkeys.length} atributos binários (câmbio automático, teto solar, ADAS, couro, …)
  são extraídos por expressões regulares do título, descrição e lista de opcionais. Quando a fonte não traz lista de equipamentos (FIPE, catálogo),
  o atributo recebe a <i>probabilidade</i> observada nos anúncios do mesmo modelo e acabamento.</p>
  <p><b>3. Programação Linear — valor de cada atributo.</b> Modelo hedônico <code>preço = base + Σ valorⱼ · atributoⱼ</code> ajustado por
  regressão quantílica (mediana), escrita como programa linear e resolvida pelo HiGHS:</p>
  <div class="formula">min  Σᵢ wᵢ·[ τ·uᵢ + (1−τ)·vᵢ ]  +  λ·Σⱼ (βⱼ⁺ + βⱼ⁻)
s.a. Σⱼ xᵢⱼ·(βⱼ⁺ − βⱼ⁻) + uᵢ − vᵢ = preçoᵢ      ∀ i
     βⱼ⁻ = 0  para equipamentos e potência  (um item não reduz o valor)
     βⱼ⁺ = 0  para idade e quilometragem     (uso não aumenta o valor)
     β, u, v ≥ 0,   τ = 0,5</div>
  <p>A perda L1 torna o ajuste robusto a anúncios com preço errado; as restrições garantem valores economicamente coerentes. O intervalo de confiança de
  90% vem de ${S.meta.runs?.build ? "" : ""}reamostragem <i>bootstrap</i>; τ = 0,25 e 0,75 dão as faixas baixa/alta do mercado. Há um modelo global e um por carroceria
  (o valor de um teto solar em uma picape não é o mesmo que em um hatch). Uma segunda versão sobre ln(preço) dá o efeito <b>percentual</b>.</p>
  <p><b>4. Machine Learning.</b> Gradient Boosting (<code>HistGradientBoostingRegressor</code>) sobre ln(preço), com as mesmas restrições monotônicas do LP,
  regressão quantílica P10/P90 para a faixa de preço justo e valor contrafactual de cada atributo (prever o mesmo carro com e sem o item).</p>
  <p><b>5. Estimativa final.</b> Média geométrica do LP-log (${Math.round((w.lp_log || 0) * 100)}%) e do ML (${Math.round((w.gbm || 0) * 100)}%), peso escolhido para
  minimizar o erro mediano nas predições fora da amostra (validação cruzada). Nas linhas de treino, a estimativa exibida é <i>out-of-fold</i> (o modelo não viu aquele preço), para que o desvio
  seja honesto.</p>
  <p><b>Limitações.</b> Anúncios mostram preço pedido, não de venda. Equipamentos imputados reduzem a precisão por atributo. Atributos muito correlacionados
  (ex.: couro e teto solar em versões topo) dividem o valor entre si — compare LP × ML e os intervalos. ${m.listings_real ? "" : "<b>Ainda não há anúncios coletados</b>: por enquanto o modelo é treinado com preços sugeridos 0 km e a Tabela FIPE, e os equipamentos vêm só do nome da versão."}</p>`;
  const runs = Object.entries(m.runs || {}).map(([step, r]) => ({ step, quando: r.quando, stats: r.stats }));
  table($("#runsTable"), [
    { k: "step", l: "Etapa" },
    { k: "quando", l: "Quando", f: (v) => (v ? new Date(v).toLocaleString("pt-BR") : "—") },
    { k: "stats", l: "Resultado", f: (v) => `<span class="small">${esc(Object.entries(v || {}).filter(([k]) => k !== "segundos").map(([k, x]) => `${k}: ${typeof x === "object" ? JSON.stringify(x) : x}`).join(" · ")).slice(0, 220)}</span>` },
  ], runs);
};

// ================================================================== init
function theme() {
  const cur = document.documentElement.dataset.theme;
  const dark = cur ? cur === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = dark ? "light" : "dark";
  tryStore.set("cnp-theme", document.documentElement.dataset.theme);
  rerenderAll();
}

(async function init() {
  const t = tryStore.get("cnp-theme");
  if (t) document.documentElement.dataset.theme = t;
  $("#themeBtn").onclick = theme;
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (!document.documentElement.dataset.theme) rerenderAll(); });
  try { await load(); } catch (e) {
    $("main").innerHTML = `<div class="card empty"><h3>Dados não encontrados</h3><p>Rode <code>python -m carnparts run</code> para gerar <code>docs/data/*.json</code>.<br><span class="small">${esc(e.message)}</span></p></div>`;
    $("#metaLine").textContent = "";
    return;
  }
  const m = S.meta;
  $("#metaLine").textContent = `Atualizado em ${new Date(m.generated_at).toLocaleString("pt-BR")}${m.fipe_ref ? ` · FIPE ${m.fipe_ref}` : ""}`;
  $("#footGen").textContent = ` Gerado em ${new Date(m.generated_at).toLocaleString("pt-BR")}.`;
  if (!m.listings_real) {
    $("#dataBanner").hidden = false;
    $("#dataText").textContent = "Ainda não há anúncios de concessionárias, revendedores ou particulares na base: as análises usam preços sugeridos 0 km, Tabela FIPE, referências e notícias (todos reais). Verifique o status das fontes de anúncios na aba Metodologia.";
  }
  $$(".tab").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  window.addEventListener("hashchange", () => { const v = location.hash.slice(1); if (RENDER[v] && v !== S.view) show(v); });
  window.addEventListener("resize", () => Object.values(S.charts).forEach((c) => c.resize()));
  const start = (location.hash || "").slice(1) || tryStore.get("cnp-view") || "overview";
  show(RENDER[start] ? start : "overview");
})();
