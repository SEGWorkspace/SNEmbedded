/* ProAnaly report renderer: vanilla JS + inline SVG, works offline and inside the desktop app. */
(function () {
  "use strict";
  const D = JSON.parse(document.getElementById("proanaly-data").textContent);
  const SEV = ["Critical", "High", "Medium", "Low", "Info"];
  const SEVCOL = { Critical: "#C8102E", High: "#8B0A1F", Medium: "#4B5563", Low: "#9CA3AF", Info: "#D1D5DB" };
  const SECCOL = { ".data": "#111111", ".bss": "#6B7280", ".rodata": "#C8102E", stack: "#9CA3AF" };
  const F = D.functions, V = D.variables;
  const $ = (s, el) => (el || document).querySelector(s);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtB = n => n >= 1048576 ? (n / 1048576).toFixed(2) + " MB" : n >= 1024 ? (n / 1024).toFixed(1) + " KB" : n + " B";
  const fname = i => i >= 0 && F[i] ? F[i].name : "<file scope>";
  const badge = s => `<span class="badge sev-${s}">${s === "Critical" ? "&#9650; " : s === "High" ? "&#9679; " : ""}${s}</span>`;
  const params = new URLSearchParams(location.search);
  if (params.get("embed")) document.body.classList.add("embedded");
  const PRINT = !!params.get("print");
  if (PRINT) document.body.classList.add("printing");

  /* ---------- tabs ---------- */
  const PAGES = [["overview", "Overview"], ["findings", "Analysis"], ["memory", "Memory"], ["relations", "Relations"],
    ["symbols", "Symbols"], ["system", "Tasks & timing"], ["compliance", "Compliance"], ["recommendations", "Safety measures"]];
  const rendered = {};
  function show(id) {
    document.querySelectorAll("section.page").forEach(s => s.classList.toggle("active", s.id === "page-" + id));
    document.querySelectorAll("nav.tabs button").forEach(b => b.classList.toggle("active", b.dataset.page === id));
    if (!rendered[id]) { rendered[id] = true; RENDER[id](); }
    if (!params.get("embed")) history.replaceState(null, "", "#" + id);
  }
  window.proanalyShow = show;

  function init() {
    $("#hdr-meta").textContent = `${D.meta.name}  ·  ${D.meta.profile}  ·  ${D.meta.date}  ·  ProAnaly ${D.meta.version}`;
    const nav = $("nav.tabs");
    PAGES.forEach(([id, label]) => {
      const b = document.createElement("button");
      b.textContent = label; b.dataset.page = id; b.onclick = () => show(id);
      nav.appendChild(b);
    });
    if (PRINT) {
      PAGES.forEach(([id]) => { rendered[id] = true; RENDER[id](); });
      document.querySelectorAll("section.page").forEach(s => s.classList.add("active"));
      document.querySelectorAll(".finding").forEach(f => f.classList.add("open"));
      document.body.dataset.ready = "1";
      return;
    }
    const start = params.get("page") || (location.hash || "#overview").slice(1);
    show(PAGES.some(p => p[0] === start) ? start : "overview");
    document.body.dataset.ready = "1";
  }

  /* ---------- shared bits ---------- */
  function tile(k, v, s, alert) {
    return `<div class="tile${alert ? " alert" : ""}"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div>${s ? `<div class="s">${esc(s)}</div>` : ""}</div>`;
  }
  function sortable(table) {
    table.querySelectorAll("th").forEach((th, col) => {
      th.onclick = () => {
        const tb = table.tBodies[0], rows = Array.from(tb.rows);
        const dir = th.dataset.dir === "asc" ? -1 : 1; th.dataset.dir = dir === 1 ? "asc" : "desc";
        const num = th.classList.contains("num");
        rows.sort((a, b) => {
          const x = a.cells[col].dataset.v ?? a.cells[col].textContent, y = b.cells[col].dataset.v ?? b.cells[col].textContent;
          return (num ? (parseFloat(x) || 0) - (parseFloat(y) || 0) : x.localeCompare(y)) * dir;
        });
        rows.forEach(r => tb.appendChild(r));
      };
    });
  }
  function codeBlock(file, line, ctx) {
    const src = D.sources[file]; if (!src) return "";
    ctx = ctx || 3;
    const a = Math.max(1, line - ctx), b = Math.min(src.length, line + ctx);
    let h = '<pre class="code">';
    for (let i = a; i <= b; i++) h += `<div class="${i === line ? "hl" : ""}"><span class="ln">${i}</span>${esc(src[i - 1])}</div>`;
    return h + "</pre>";
  }
  function hbar(items, opts) {
    /* items: [{label, parts:[{v,c,n}], title}] horizontal stacked bars, SVG */
    opts = opts || {};
    const W = opts.width || 760, lw = opts.labelWidth || 220, rh = 22, gap = 6;
    const max = Math.max(1, opts.max || Math.max(...items.map(i => i.parts.reduce((s, p) => s + p.v, 0))));
    const H = items.length * (rh + gap) + 24;
    const sc = v => v / max * (W - lw - 80);
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="${esc(opts.title || "bar chart")}">`;
    items.forEach((it, i) => {
      const y = i * (rh + gap) + 4;
      s += `<text x="${lw - 8}" y="${y + rh / 2 + 4}" text-anchor="end" font-size="12" fill="#111">${esc(it.label.length > 34 ? "…" + it.label.slice(-33) : it.label)}</text>`;
      let x = lw, tot = 0;
      it.parts.forEach(p => {
        const w = sc(p.v);
        if (w > 0) s += `<rect x="${x}" y="${y}" width="${w}" height="${rh}" fill="${p.c}"><title>${esc(it.label)}: ${esc(p.n)} ${fmtB(p.v)}</title></rect>`;
        x += w; tot += p.v;
      });
      s += `<text x="${x + 6}" y="${y + rh / 2 + 4}" font-size="12" fill="#4B5563">${fmtB(tot)}</text>`;
    });
    if (opts.limit) {
      const lx = lw + sc(opts.limit);
      s += `<line x1="${lx}" x2="${lx}" y1="0" y2="${H - 18}" stroke="#C8102E" stroke-dasharray="4 3"/><text x="${lx}" y="${H - 4}" text-anchor="middle" font-size="11" fill="#C8102E">${esc(opts.limitLabel || "budget")}</text>`;
    }
    return s + "</svg>";
  }

  /* ---------- overview ---------- */
  function renderOverview() {
    const S = D.summary, T = D.memory.totals || {}, B = D.memory.budgets || {};
    const sev = S.findings;
    let h = `<h2>${esc(D.meta.name)}</h2><p class="lead">${esc(D.meta.root)}<br>Target: ${esc(D.meta.profile)} (${esc(D.meta.triple)})${D.meta.compile_db ? " · flags from compile_commands.json" : ""}</p>`;
    h += '<div class="tiles">' +
      tile("Files", S.files, `${S.source_files} .c · ${S.header_files} .h · ${S.lines} lines`) +
      tile("Functions", S.functions, `${S.statements} statements · ${S.loops} loops`) +
      tile("Variables", S.variables, `${S.storage.global} global · ${S.storage.file_static} static · ${S.storage.local_static} local static`) +
      tile("Macros", S.macros, `${S.accesses} recorded accesses`) +
      tile("RAM (est.)", fmtB(T.ram || 0), `.data ${fmtB(T.data || 0)} · .bss ${fmtB(T.bss || 0)} · stack ${fmtB(T.worst_stack || 0)}`, B.ram && T.ram > B.ram) +
      tile("Flash data", fmtB(T.flash_data || 0), `.rodata ${fmtB(T.rodata || 0)} + .data init`, B.flash && T.flash_data > B.flash) +
      tile("Worst stack", fmtB(T.worst_stack || 0), `budget ${B.stack ? fmtB(B.stack) : "not set"}`, B.stack && T.worst_stack > B.stack) +
      tile("Parse errors", S.parse_errors, S.parse_errors ? "results for those files are less certain" : "all files parsed", S.parse_errors > 0) +
      "</div>";
    if (!D.meta.analyzed) {
      h += '<div class="empty">Press <b>Analyze</b> to run the safety checks. Symbols, relations and memory are already available.</div>';
    } else {
      h += '<div class="grid2"><div class="card"><h3 style="margin-top:0">Findings by severity</h3>' + sevChart(sev) + '</div>';
      h += '<div class="card"><h3 style="margin-top:0">Top risks</h3>' + topRisks() + '</div></div>';
      h += '<div class="card"><h3 style="margin-top:0">Where the risks are: findings per file and rule group</h3>' + heatmap() + '</div>';
      if (D.baseline || (D.history && D.history.length > 1)) h += '<div class="grid2">' + baselineCard() + trendCard() + '</div>';
      if (D.ai_review) h += aiCard();
    }
    $("#page-overview").innerHTML = h;
    document.querySelectorAll("#page-overview [data-finding]").forEach(el => el.onclick = () => { show("findings"); openFinding(+el.dataset.finding); });
  }
  function sevChart(sev) {
    const items = SEV.filter(s => s !== "Info").map(s => ({ s, n: sev[s] || 0 }));
    const max = Math.max(1, ...items.map(i => i.n));
    const W = 520, rh = 28;
    let s = `<svg viewBox="0 0 ${W} ${items.length * (rh + 8) + 8}" width="100%" role="img" aria-label="Findings by severity">`;
    items.forEach((it, i) => {
      const y = i * (rh + 8) + 4, w = it.n / max * (W - 170);
      s += `<text x="90" y="${y + 19}" text-anchor="end" font-size="13" font-weight="600" fill="#111">${it.s}</text>`;
      s += `<rect x="100" y="${y}" width="${Math.max(w, 2)}" height="${rh}" rx="3" fill="${SEVCOL[it.s]}"/>`;
      s += `<text x="${100 + Math.max(w, 2) + 8}" y="${y + 19}" font-size="13" fill="#111">${it.n}</text>`;
    });
    return s + "</svg>";
  }
  function topRisks() {
    const list = D.findings.map((f, i) => [f, i]).filter(([f]) => !f.suppressed).slice(0, 6);
    if (!list.length) return '<div class="muted">No findings. Nice.</div>';
    return "<table>" + list.map(([f, i]) => `<tr><td>${badge(f.severity)}</td><td><span class="linkish" data-finding="${i}">${esc(f.title)}</span><div class="small muted">${esc(f.file)}:${f.line}${f.function ? " · " + esc(f.function) : ""}</div></td></tr>`).join("") + "</table>";
  }
  function heatmap() {
    const groups = Object.keys(D.groups);
    const byFile = {};
    D.findings.forEach(f => { if (f.suppressed || !f.file) return; const g = f.rule.split("-")[0]; (byFile[f.file] = byFile[f.file] || {})[g] = ((byFile[f.file] || {})[g] || 0) + 1; });
    const files = Object.keys(byFile).sort((a, b) => sum(byFile[b]) - sum(byFile[a]));
    if (!files.length) return '<div class="muted">No findings.</div>';
    const max = Math.max(...files.flatMap(f => groups.map(g => byFile[f][g] || 0)));
    let h = '<div class="scroll"><table class="heat"><thead><tr><th>File</th>' + groups.map(g => `<th style="text-align:center" title="${esc(D.groups[g])}">${esc(g)}</th>`).join("") + '<th class="num">Total</th></tr></thead><tbody>';
    files.forEach(f => {
      h += `<tr><td style="text-align:left;font-weight:400">${esc(f)}</td>` + groups.map(g => {
        const n = byFile[f][g] || 0, a = n ? 0.15 + 0.85 * n / max : 0;
        return `<td style="background:rgba(200,16,46,${a.toFixed(2)});color:${a > 0.55 ? "#fff" : "#111"}">${n || ""}</td>`;
      }).join("") + `<td class="num">${sum(byFile[f])}</td></tr>`;
    });
    return h + '</tbody></table></div><div class="small muted" style="margin-top:6px">' + groups.map(g => `<b>${esc(g)}</b> ${esc(D.groups[g])}`).join(" · ") + "</div>";
  }
  const sum = o => Object.values(o).reduce((a, b) => a + b, 0);
  const signed = n => (n > 0 ? "+" : "") + n;
  function baselineCard() {
    const b = D.baseline;
    if (!b) return "";
    const m = b.memory || {};
    return `<div class="card"><h3 style="margin-top:0">Compared with baseline</h3><p class="small muted" style="margin-top:0">${esc(b.label || "baseline")} from ${esc(b.date || "")}</p>
      <div class="tiles">${tile("New findings", b.new, "not in the baseline", b.new > 0)}${tile("Fixed", b.fixed.length, "gone since the baseline")}${tile("Still open", b.existing, "also in the baseline")}</div>
      <table><thead><tr><th>Memory</th><th class="num">Baseline</th><th class="num">Now</th><th class="num">Change</th></tr></thead><tbody>${Object.entries(m).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${fmtB(v.before)}</td><td class="num">${fmtB(v.after)}</td><td class="num" style="color:${v.delta > 0 ? "#C8102E" : "#111"}">${signed(v.delta)} B</td></tr>`).join("")}</tbody></table>
      ${b.fixed.length ? `<details><summary class="small">Fixed findings (${b.fixed.length})</summary><ul class="small">${b.fixed.slice(0, 50).map(f => `<li>${esc(f.rule)} ${esc(f.title)} · ${esc(f.file)}:${f.line}</li>`).join("")}</ul></details>` : ""}</div>`;
  }
  function trendCard() {
    const H = D.history || [];
    if (H.length < 2) return "";
    const W = 560, Ht = 220, pl = 40, pb = 30, sevs = ["Critical", "High", "Medium", "Low"];
    const tot = H.map(h => sevs.reduce((s, k) => s + (h.counts[k] || 0), 0));
    const max = Math.max(1, ...tot);
    const x = i => pl + i * (W - pl - 20) / (H.length - 1), y = v => Ht - pb - v / max * (Ht - pb - 16);
    let s = `<svg viewBox="0 0 ${W} ${Ht}" width="100%" role="img" aria-label="Findings over time">`;
    for (let g = 0; g <= 4; g++) { const v = Math.round(max * g / 4); s += `<line x1="${pl}" x2="${W - 20}" y1="${y(v)}" y2="${y(v)}" stroke="#E5E7EB"/><text x="${pl - 6}" y="${y(v) + 4}" font-size="10" text-anchor="end" fill="#6B7280">${v}</text>`; }
    sevs.forEach(k => {
      const pts = H.map((h, i) => `${x(i)},${y(h.counts[k] || 0)}`).join(" ");
      s += `<polyline points="${pts}" fill="none" stroke="${SEVCOL[k]}" stroke-width="2"/>`;
      H.forEach((h, i) => { s += `<circle cx="${x(i)}" cy="${y(h.counts[k] || 0)}" r="3" fill="${SEVCOL[k]}"><title>${esc(h.date)} ${k}: ${h.counts[k] || 0}</title></circle>`; });
    });
    [0, H.length - 1].forEach(i => { s += `<text x="${x(i)}" y="${Ht - 10}" font-size="10" text-anchor="${i ? "end" : "start"}" fill="#6B7280">${esc((H[i].date || "").slice(0, 10))}</text>`; });
    s += "</svg>";
    return `<div class="card"><h3 style="margin-top:0">Trend (${H.length} runs)</h3><div class="legend">${sevs.map(k => `<span><i style="background:${SEVCOL[k]}"></i>${k}</span>`).join("")}</div>${s}</div>`;
  }
  function aiCard() {
    const a = D.ai_review;
    return `<div class="card"><h3 style="margin-top:0">AI review (${esc(a.model)})</h3><div class="tiles">${tile("Reviewed", a.reviewed, "most severe findings first")}${tile("Confirmed", a.true_positive, "real defects")}${tile("Doubtful", a.false_positive, "likely false positives", a.false_positive > 0)}${tile("Undecided", a.uncertain, "need more context")}</div>${(a.errors || []).map(e => `<div class="small muted">${esc(e)}</div>`).join("")}<p class="small muted">AI verdicts are advice for the reviewer, not proof. Each one is shown on its finding in the Analysis tab.</p></div>`;
  }
  function diffBlock(p) {
    if (!p || !p.file) return "";
    const parts = [p].concat(p.more || []);
    return '<div class="small" style="margin-top:8px"><b>Fix preview</b> (not applied: export it as a patch from the app or with --patch)</div>' + parts.map(q =>
      `<pre class="code diff"><div class="dh">${esc(q.file)}:${q.line}</div><div class="del">- ${esc(q.old)}</div>${q.new.split("\n").map(l => `<div class="add">+ ${esc(l)}</div>`).join("")}</pre>`).join("");
  }
  const AIV = { true_positive: ["Confirmed by AI", "red"], false_positive: ["AI: likely false positive", ""], uncertain: ["AI: undecided", ""] };
  function aiBlock(ai) {
    if (!ai || !ai.verdict) return "";
    return `<div class="aibox"><b>${esc(AIV[ai.verdict][0])}</b> <span class="small muted">(${esc(ai.model || "")})</span><div>${esc(ai.explanation)}</div>${ai.fix ? `<pre class="code">${esc(ai.fix)}</pre>` : ""}</div>`;
  }

  /* ---------- findings ---------- */
  const fstate = { sev: new Set(SEV), q: "", group: "", showSupp: true };
  function renderFindings() {
    const el = $("#page-findings");
    if (!D.meta.analyzed) { el.innerHTML = '<h2>Analysis</h2><div class="empty">Not analyzed yet. Press <b>Analyze</b>.</div>'; return; }
    let h = `<h2>Analysis findings</h2><p class="lead">${D.findings.length} findings from ${D.rules.length} rules. Click a finding to see the code, the explanation and the fix.</p>`;
    h += '<div class="toolbar">' + SEV.map(s => `<button class="btn on" data-sev="${s}">${s} (${D.findings.filter(f => f.severity === s).length})</button>`).join("") +
      `<select id="f-group"><option value="">All rule groups</option>${Object.entries(D.groups).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select>` +
      (D.baseline ? '<button class="btn" id="f-new">Only new</button>' : "") +
      '<input type="search" id="f-q" placeholder="Search file, function, variable, rule…"></div><div id="f-list"></div>';
    el.innerHTML = h;
    el.querySelectorAll("[data-sev]").forEach(b => b.onclick = () => { const s = b.dataset.sev; fstate.sev.has(s) ? fstate.sev.delete(s) : fstate.sev.add(s); b.classList.toggle("on"); listFindings(); });
    $("#f-q").oninput = e => { fstate.q = e.target.value.toLowerCase(); listFindings(); };
    $("#f-group").onchange = e => { fstate.group = e.target.value; listFindings(); };
    if ($("#f-new")) $("#f-new").onclick = e => { fstate.onlyNew = !fstate.onlyNew; e.target.classList.toggle("on", fstate.onlyNew); listFindings(); };
    listFindings();
  }
  function listFindings() {
    const out = [];
    D.findings.forEach((f, i) => {
      if (!fstate.sev.has(f.severity)) return;
      if (fstate.group && f.rule.split("-")[0] !== fstate.group) return;
      if (fstate.onlyNew && f.status !== "new") return;
      if (fstate.q && !(f.rule + f.title + f.file + f.function + f.symbol + f.message).toLowerCase().includes(fstate.q)) return;
      const refs = Object.entries(f.refs || {}).filter(([, v]) => v && v !== "-").map(([k, v]) => `<span class="chip">${esc(k)}: ${esc(v)}</span>`).join("");
      out.push(`<div class="finding ${f.severity}${f.suppressed ? " suppressed" : ""}" id="finding-${i}">
        <div class="head">${badge(f.severity)}<span class="chip black">${esc(f.rule)}</span><span class="t">${esc(f.title)}</span>
        <span class="chip">${esc(f.confidence)} confidence</span>${f.suppressed ? '<span class="chip">suppressed</span>' : ""}${f.status === "new" ? '<span class="chip red">new</span>' : ""}${f.ai && f.ai.verdict ? `<span class="chip ${AIV[f.ai.verdict][1]}">${esc(AIV[f.ai.verdict][0])}</span>` : ""}${f.patch && f.patch.file ? '<span class="chip">fix preview</span>' : ""}
        <span class="loc">${esc(f.file)}:${f.line}${f.function ? " · " + esc(f.function) : ""}</span></div>
        <div class="body"><div class="msg">${esc(f.message)}</div>${codeBlock(f.file, f.line)}
        <div class="fix"><b>Fix:</b> ${esc(f.fix)}</div>${diffBlock(f.patch)}${aiBlock(f.ai)}${refs}${f.suppressed ? `<div class="small muted">Suppressed: ${esc(f.suppress_reason)}</div>` : ""}</div></div>`);
    });
    $("#f-list").innerHTML = out.join("") || '<div class="empty">No findings match the filter.</div>';
    document.querySelectorAll(".finding .head").forEach(h => h.onclick = () => h.parentElement.classList.toggle("open"));
  }
  function openFinding(i) {
    const el = $("#finding-" + i); if (!el) return;
    el.classList.add("open"); el.scrollIntoView({ block: "center" });
  }
  window.proanalyOpenFinding = i => { show("findings"); openFinding(i); };

  /* ---------- memory ---------- */
  function renderMemory() {
    const T = D.memory.totals || {}, B = D.memory.budgets || {};
    let h = `<h2>Memory usage</h2><p class="lead">Static memory is fixed at link time (.data, .bss, .rodata). Runtime memory is the stack: each function's frame and the deepest call path${D.memory.measured ? " (frame sizes measured from GCC .su files)" : " (estimated from local variables; add GCC -fstack-usage output for exact frames)"}.</p>`;
    h += '<div class="tiles">' + tile(".data", fmtB(T.data || 0), "RAM, initialised (copied from flash)") + tile(".bss", fmtB(T.bss || 0), "RAM, zeroed at start-up") +
      tile(".rodata", fmtB(T.rodata || 0), "flash, const tables") + tile("Task stack", fmtB(T.task_stack || 0), "deepest task call path") +
      tile("ISR stack", fmtB(T.isr_stack || 0), "deepest ISR + exception frame") +
      tile("Total RAM", fmtB(T.ram || 0), B.ram ? `${Math.round(100 * T.ram / B.ram)}% of ${fmtB(B.ram)}` : "no budget set", B.ram && T.ram > B.ram) + "</div>";
    if (B.ram || B.stack || B.flash) {
      h += '<div class="card"><h3 style="margin-top:0">Budgets</h3><table>';
      [["RAM", T.ram, B.ram], ["Stack", T.worst_stack, B.stack], ["Flash data", T.flash_data, B.flash]].forEach(([n, v, b]) => {
        if (!b) return; const pct = Math.min(100, 100 * v / b);
        h += `<tr><td style="width:120px">${n}</td><td><div class="bar-track"><div class="bar-fill${v > b ? " over" : ""}" style="width:${pct}%"></div></div></td><td class="num" style="width:220px">${fmtB(v)} of ${fmtB(b)} (${(100 * v / b).toFixed(1)}%)</td></tr>`;
      });
      h += "</table></div>";
    }
    const files = D.files.filter(f => f.data + f.bss + f.rodata > 0).sort((a, b) => (b.data + b.bss + b.rodata) - (a.data + a.bss + a.rodata)).slice(0, 30);
    h += '<div class="card"><h3 style="margin-top:0">Static memory per file</h3><div class="legend"><span><i style="background:#111"></i>.data</span><span><i style="background:#6B7280"></i>.bss</span><span><i style="background:#C8102E"></i>.rodata</span></div>';
    h += files.length ? hbar(files.map(f => ({ label: f.path, parts: [{ v: f.data, c: SECCOL[".data"], n: ".data" }, { v: f.bss, c: SECCOL[".bss"], n: ".bss" }, { v: f.rodata, c: SECCOL[".rodata"], n: ".rodata" }] })), { title: "Static memory per file" }) : '<div class="muted">No static data.</div>';
    h += "</div>";
    h += exactCard();
    h += '<div class="card"><h3 style="margin-top:0">Biggest objects</h3><div class="toolbar"><button class="btn on" data-tm="ram">RAM (.data + .bss)</button><button class="btn" data-tm="flash">Flash (.rodata)</button></div><div id="treemap"></div></div>';
    h += '<div class="grid2"><div class="card"><h3 style="margin-top:0">Worst-case stack path</h3><div id="stackpath"></div></div>';
    h += '<div class="card"><h3 style="margin-top:0">Functions by worst-case stack</h3><div class="scroll" style="max-height:420px"><table id="stack-tbl"><thead><tr><th>Function</th><th>File</th><th class="num">Own frame</th><th class="num">Worst path</th><th>Notes</th></tr></thead><tbody>' +
      F.map((f, i) => [f, i]).filter(([f]) => f.defined).sort((a, b) => b[0].worst - a[0].worst).map(([f, i]) =>
        `<tr><td><span class="linkish" data-stack="${i}">${esc(f.name)}</span></td><td class="small">${esc(f.file)}:${f.line}</td><td class="num" data-v="${f.frame}">${f.measured != null ? f.measured + " (measured)" : f.frame}</td><td class="num" data-v="${f.worst}">${f.worst}</td><td>${f.isr ? '<span class="chip red">ISR</span>' : ""}${f.rec ? '<span class="chip red">recursive</span>' : ""}${f.fp ? '<span class="chip">fn pointer</span>' : ""}${f.entry ? '<span class="chip black">entry</span>' : ""}</td></tr>`).join("") +
      "</tbody></table></div></div></div>";
    $("#page-memory").innerHTML = h;
    sortable($("#stack-tbl"));
    document.querySelectorAll("[data-tm]").forEach(b => b.onclick = () => { document.querySelectorAll("[data-tm]").forEach(x => x.classList.toggle("on", x === b)); treemap(b.dataset.tm); });
    document.querySelectorAll("[data-stack]").forEach(el => el.onclick = () => stackPath(+el.dataset.stack));
    treemap("ram");
    const wt = D.memory.worst_task;
    stackPath(wt ? wt.function : F.findIndex(f => f.defined));
  }
  function exactCard() {
    const X = D.memory.exact;
    if (!X || !X.sections) return '<div class="card small muted">Figures above are estimates from the source. Load the linked .elf and/or the linker .map file to compare with the exact sizes.</div>';
    const T = D.memory.totals || {}, S = X.sections;
    let h = `<div class="card"><h3 style="margin-top:0">Estimated vs. linker (exact)</h3><p class="small muted" style="margin-top:0">From ${X.sources.map(esc).join(", ")}. The image also contains start-up code and libraries, so totals are higher than the project's own share.</p>`;
    h += '<table><thead><tr><th>Section</th><th class="num">Estimated</th><th class="num">Linker</th><th class="num">Difference</th></tr></thead><tbody>' +
      ["data", "bss", "rodata"].map(k => `<tr><td>.${k}</td><td class="num">${fmtB(T[k] || 0)}</td><td class="num">${fmtB(S[k] || 0)}</td><td class="num">${signed((S[k] || 0) - (T[k] || 0))} B</td></tr>`).join("") +
      `<tr><td>.text (code)</td><td class="num">-</td><td class="num">${fmtB(S.text || 0)}</td><td></td></tr><tr><td><b>Flash</b> (.text + .rodata + .data)</td><td></td><td class="num"><b>${fmtB(X.flash || 0)}</b></td><td></td></tr></tbody></table>`;
    const vs = X.symbols.filter(s => s.kind === "variable"), fs = X.symbols.filter(s => s.kind === "function").sort((a, b) => b.measured - a.measured);
    const off = vs.filter(s => s.estimated !== s.measured);
    h += `<div class="grid2"><div><h4>Variables: ${vs.length} matched, ${off.length} differ</h4><div class="scroll" style="max-height:300px"><table><thead><tr><th>Variable</th><th class="num">Estimated</th><th class="num">Linker</th><th>Section</th></tr></thead><tbody>${(off.length ? off : vs).slice(0, 200).map(s => `<tr><td>${esc(s.name)}</td><td class="num">${s.estimated}</td><td class="num"${s.estimated !== s.measured ? ' style="color:#C8102E"' : ""}>${s.measured}</td><td class="small">${esc(s.section)}</td></tr>`).join("")}</tbody></table></div></div>`;
    h += `<div><h4>Code size per function (top 30)</h4>${fs.length ? hbar(fs.slice(0, 30).map(s => ({ label: s.name, parts: [{ v: s.measured, c: "#111", n: ".text" }] })), { title: "code size", labelWidth: 200, width: 560 }) : '<div class="muted">No function symbols matched.</div>'}</div></div>`;
    if (X.files && X.files.length) h += '<h4>Per file (from the .map)</h4><table><thead><tr><th>File</th><th class="num">.text</th><th class="num">.data est / map</th><th class="num">.bss est / map</th><th class="num">.rodata est / map</th></tr></thead><tbody>' +
      X.files.map(r => `<tr><td>${esc(r.file)}</td><td class="num">${r.measured.text}</td>${["data", "bss", "rodata"].map(k => `<td class="num">${r.estimated[k]} / ${r.measured[k]}</td>`).join("")}</tr>`).join("") + "</tbody></table>";
    return h + "</div>";
  }
  function stackPath(fi) {
    const el = $("#stackpath"); if (!el) return;
    if (fi < 0 || !F[fi]) { el.innerHTML = '<div class="muted">No functions.</div>'; return; }
    const path = F[fi].path.length ? F[fi].path : [fi];
    const items = path.map(i => ({ label: F[i] ? F[i].name : "?", parts: [{ v: F[i] ? (F[i].measured != null ? F[i].measured : F[i].frame) : 0, c: F[i] && F[i].isr ? "#C8102E" : "#111", n: "frame" }] }));
    el.innerHTML = `<p class="small muted" style="margin-top:0">Deepest call chain from <b>${esc(F[fi].name)}</b>: ${fmtB(F[fi].worst)} in total. Each bar is one function's own frame, top caller first.</p>` + hbar(items, { title: "stack path", labelWidth: 200, width: 640 });
  }
  function treemap(kind) {
    const secs = kind === "ram" ? [".data", ".bss"] : [".rodata"];
    const items = V.filter(v => secs.includes(v.section) && v.size > 0).sort((a, b) => b.size - a.size);
    const el = $("#treemap");
    if (!items.length) { el.innerHTML = '<div class="muted">Nothing in this memory area.</div>'; return; }
    const top = items.slice(0, 60), rest = items.slice(60).reduce((s, v) => s + v.size, 0);
    const data = top.map(v => ({ n: v.name, f: v.file, s: v.size, c: SECCOL[v.section], sec: v.section }));
    if (rest) data.push({ n: `${items.length - 60} smaller objects`, f: "", s: rest, c: "#D1D5DB", sec: "" });
    const W = 1000, H = 360, rects = squarify(data, 0, 0, W, H);
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Biggest objects">`;
    rects.forEach(r => {
      s += `<g><rect x="${r.x + 1}" y="${r.y + 1}" width="${Math.max(r.w - 2, 0)}" height="${Math.max(r.h - 2, 0)}" fill="${r.d.c}" rx="3"><title>${esc(r.d.n)} ${esc(r.d.sec)} ${fmtB(r.d.s)} ${esc(r.d.f)}</title></rect>`;
      if (r.w > 70 && r.h > 30) s += `<text x="${r.x + 7}" y="${r.y + 17}" font-size="12" font-weight="600" fill="${r.d.c === "#D1D5DB" ? "#111" : "#fff"}">${esc(r.d.n.slice(0, Math.floor(r.w / 7.5)))}</text><text x="${r.x + 7}" y="${r.y + 32}" font-size="11" fill="${r.d.c === "#D1D5DB" ? "#4B5563" : "#E5E7EB"}">${fmtB(r.d.s)}</text>`;
      s += "</g>";
    });
    el.innerHTML = s + "</svg>";
  }
  function squarify(data, x, y, w, h) {
    const total = data.reduce((s, d) => s + d.s, 0), out = [];
    const items = data.map(d => ({ d, a: d.s / total * w * h }));
    let row = [], rx = x, ry = y, rw = w, rh = h;
    const worst = (r, side) => { const s = r.reduce((a, b) => a + b.a, 0); const mx = Math.max(...r.map(i => i.a)), mn = Math.min(...r.map(i => i.a)); return Math.max(side * side * mx / (s * s), (s * s) / (side * side * mn)); };
    const lay = r => {
      const s = r.reduce((a, b) => a + b.a, 0);
      if (rw >= rh) { const cw = s / rh; let cy = ry; r.forEach(i => { const ih = i.a / cw; out.push({ d: i.d, x: rx, y: cy, w: cw, h: ih }); cy += ih; }); rx += cw; rw -= cw; }
      else { const ch = s / rw; let cx = rx; r.forEach(i => { const iw = i.a / ch; out.push({ d: i.d, x: cx, y: ry, w: iw, h: ch }); cx += iw; }); ry += ch; rh -= ch; }
    };
    items.forEach(it => {
      const side = Math.min(rw, rh);
      if (!row.length || worst(row.concat([it]), side) <= worst(row, side)) row.push(it);
      else { lay(row); row = [it]; }
    });
    if (row.length) lay(row);
    return out;
  }

  /* ---------- relations ---------- */
  function renderRelations() {
    let h = `<h2>Relations</h2><p class="lead">Pick a variable to see who reads and writes it, or a function to see its callers, callees and the data it touches. Interrupt code is red.</p>
      <div class="toolbar"><input type="search" id="r-q" list="r-list" placeholder="Type a variable or function name…"><datalist id="r-list">${V.filter(v => v.storage !== "local" && v.storage !== "param").map(v => `<option value="${esc(v.name)}">`).join("")}${F.filter(f => f.defined).map(f => `<option value="${esc(f.name)}()">`).join("")}</datalist>
      <button class="btn" id="r-shared">Shared-data matrix</button><button class="btn" id="r-calls">Call graph</button></div><div id="r-view"></div>`;
    $("#page-relations").innerHTML = h;
    $("#r-q").onchange = e => pickRelation(e.target.value.trim());
    $("#r-shared").onclick = sharedMatrix;
    $("#r-calls").onclick = callGraph;
    sharedMatrix();
  }
  function pickRelation(q) {
    if (q.endsWith("()")) { const i = F.findIndex(f => f.name === q.slice(0, -2) && f.defined); if (i >= 0) return fnGraph(i); }
    let i = V.findIndex(v => v.name === q && v.storage !== "local" && v.storage !== "param");
    if (i < 0) i = V.findIndex(v => v.name === q);
    if (i >= 0) return varGraph(i);
    const j = F.findIndex(f => f.name === q);
    if (j >= 0) return fnGraph(j);
  }
  window.proanalyShowVar = name => { show("relations"); pickRelation(name); };
  window.proanalyShowFn = name => { show("relations"); pickRelation(name + "()"); };
  function node(x, y, w, label, sub, fill, stroke, txt) {
    return `<g><rect x="${x}" y="${y}" width="${w}" height="40" rx="7" fill="${fill}" stroke="${stroke}" stroke-width="1.3"/>` +
      `<text x="${x + w / 2}" y="${y + (sub ? 17 : 25)}" text-anchor="middle" font-size="12.5" font-weight="600" fill="${txt || "#111"}">${esc(label.length > 28 ? label.slice(0, 27) + "…" : label)}</text>` +
      (sub ? `<text x="${x + w / 2}" y="${y + 32}" text-anchor="middle" font-size="11" fill="${txt ? "#E5E7EB" : "#6B7280"}">${esc(sub)}</text>` : "") + "</g>";
  }
  function edge(x1, y1, x2, y2, col, label) {
    const mx = (x1 + x2) / 2;
    return `<path d="M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}" fill="none" stroke="${col}" stroke-width="1.4" marker-end="url(#arr)"/>` +
      (label ? `<text x="${mx}" y="${(y1 + y2) / 2 - 4}" text-anchor="middle" font-size="10.5" fill="#6B7280">${esc(label)}</text>` : "");
  }
  const DEFS = '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#6B7280"/></marker></defs>';
  function varGraph(vi) {
    const v = V[vi];
    const readers = {}, writers = {};
    v.acc.forEach(([fi, k, file, line, ind]) => {
      if (k === "R" || k === "RW" || k === "&") (readers[fi] = readers[fi] || []).push((k === "&" ? "&" : "") + line);
      if (k === "W" || k === "RW") (writers[fi] = writers[fi] || []).push((ind ? "*" : "") + line);
    });
    const rs = Object.keys(readers).map(Number), ws = Object.keys(writers).map(Number);
    const n = Math.max(rs.length, ws.length, 1), H = n * 56 + 60, W = 980, cw = 230;
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="Access graph">${DEFS}`;
    s += `<text x="20" y="20" font-size="12" fill="#6B7280">WRITERS</text><text x="${W - 20}" y="20" text-anchor="end" font-size="12" fill="#6B7280">READERS</text>`;
    const cy = H / 2 - 20, cx = W / 2 - cw / 2;
    ws.forEach((fi, i) => { const y = 36 + i * 56; const isr = F[fi] && F[fi].isr; s += node(20, y, cw, fname(fi), "line " + writers[fi].slice(0, 6).join(", "), isr ? "#C8102E" : "#fff", isr ? "#C8102E" : "#D1D5DB", isr ? "#fff" : null) + edge(20 + cw, y + 20, cx, cy + 20, "#111"); });
    rs.forEach((fi, i) => { const y = 36 + i * 56; const isr = F[fi] && F[fi].isr; s += node(W - 20 - cw, y, cw, fname(fi), "line " + readers[fi].slice(0, 6).join(", "), isr ? "#C8102E" : "#fff", isr ? "#C8102E" : "#D1D5DB", isr ? "#fff" : null) + edge(cx + cw, cy + 20, W - 20 - cw, y + 20, "#6B7280"); });
    s += node(cx, cy, cw, v.name, `${v.label} · ${v.type} · ${fmtB(v.size)}`, "#111", "#111", "#fff");
    s += "</svg>";
    const fnName = v.fn >= 0 ? ` in ${esc(fname(v.fn))}` : "";
    $("#r-view").innerHTML = `<div class="card"><div class="kv"><div>Variable</div><div><b>${esc(v.name)}</b>${fnName}</div><div>Class</div><div>${esc(v.label)}${v.volatile ? " · volatile" : ""}${v.header ? " · declared in a header" : ""}</div><div>Type / size</div><div>${esc(v.type)} · ${fmtB(v.size)} · ${esc(v.section)}</div><div>Defined</div><div>${esc(v.file)}:${v.line}${v.init ? " = " + esc(v.init) : ""}</div><div>Writers / readers</div><div>${ws.length} / ${rs.length} functions</div></div></div><div class="graph-wrap">${s}</div><p class="small muted">* = written through a pointer · &amp; = address taken (may be written by the callee)</p>`;
  }
  function fnGraph(fi) {
    const f = F[fi];
    const touched = {};
    V.forEach((v, vi) => { if (v.storage === "local" || v.storage === "param") return; v.acc.forEach(([a, k]) => { if (a === fi) (touched[vi] = touched[vi] || new Set()).add(k); }); });
    const cl = f.callers, ce = f.callees, tv = Object.keys(touched).map(Number);
    const rows = Math.max(cl.length, ce.length, tv.length, 1), W = 1100, H = rows * 52 + 70, cw = 220;
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="Function relations">${DEFS}`;
    s += `<text x="20" y="20" font-size="12" fill="#6B7280">CALLERS</text><text x="${W / 2 + 140}" y="20" font-size="12" fill="#6B7280">CALLS</text><text x="${W - 20}" y="20" text-anchor="end" font-size="12" fill="#6B7280">DATA (global / static)</text>`;
    const cx = 290, cy = H / 2 - 20;
    cl.forEach((c, i) => { const y = 34 + i * 52; s += node(20, y, cw, fname(c), F[c].file, F[c].isr ? "#C8102E" : "#fff", F[c].isr ? "#C8102E" : "#D1D5DB", F[c].isr ? "#fff" : null) + edge(20 + cw, y + 20, cx, cy + 20, "#6B7280"); });
    ce.forEach((c, i) => { const y = 34 + i * 52; s += node(W / 2 + 140, y, cw - 20, fname(c), F[c].defined ? F[c].file : "library", "#F3F4F6", "#D1D5DB") + edge(cx + cw, cy + 20, W / 2 + 140, y + 20, "#111"); });
    tv.forEach((vi, i) => { const y = 34 + i * 52; const k = Array.from(touched[vi]).join("/"); s += node(W - 20 - 200, y, 200, V[vi].name, k + " · " + V[vi].label, "#fff", k.includes("W") ? "#C8102E" : "#D1D5DB"); });
    s += node(cx, cy, cw, f.name, `${fmtB(f.frame)} frame · v(G) ${f.cc}`, f.isr ? "#C8102E" : "#111", f.isr ? "#C8102E" : "#111", "#fff");
    s += "</svg>";
    $("#r-view").innerHTML = `<div class="card"><div class="kv"><div>Function</div><div><b>${esc(f.sig || f.name)}</b></div><div>Defined</div><div>${esc(f.file)}:${f.line} · ${f.loc} lines · ${f.stmts} statements</div><div>Complexity</div><div>${f.cc}</div><div>Stack</div><div>own ${fmtB(f.frame)} · worst path ${fmtB(f.worst)}</div><div>Flags</div><div>${f.isr ? '<span class="chip red">ISR</span>' : ""}${f.entry ? '<span class="chip black">entry point</span>' : ""}${f.rec ? '<span class="chip red">recursive</span>' : ""}${f.crit ? '<span class="chip">critical section</span>' : ""}${f.static ? '<span class="chip">static</span>' : ""}</div></div></div><div class="graph-wrap">${s}</div><p class="small muted">Data boxes outlined in red are written by this function.</p>`;
  }
  function sharedMatrix() {
    const shared = V.map((v, i) => [v, i]).filter(([v]) => ["global", "file_static", "local_static"].includes(v.storage)).map(([v, i]) => {
      const m = {}; v.acc.forEach(([fi, k]) => { if (fi < 0 || k === "EXPANDS") return; m[fi] = m[fi] ? (m[fi] === k ? k : (m[fi] + k).includes("W") ? "RW" : "R") : k; });
      return { v, i, m };
    }).filter(x => Object.keys(x.m).length > 1).sort((a, b) => Object.keys(b.m).length - Object.keys(a.m).length).slice(0, 60);
    if (!shared.length) { $("#r-view").innerHTML = '<div class="empty">No variable is used by more than one function.</div>'; return; }
    const fns = Array.from(new Set(shared.flatMap(x => Object.keys(x.m).map(Number)))).sort((a, b) => (F[b].isr - F[a].isr) || fname(a).localeCompare(fname(b))).slice(0, 40);
    let h = '<div class="card"><h3 style="margin-top:0">Shared-data matrix</h3><p class="small muted">Global and static variables used by more than one function. R = read, W = write, RW = both, &amp; = address taken. Red columns are interrupt code.</p><div class="scroll"><table><thead><tr><th>Variable</th>' +
      fns.map(f => `<th style="writing-mode:vertical-rl;transform:rotate(180deg);text-align:left;${F[f].isr ? "color:#C8102E" : ""}">${esc(fname(f))}</th>`).join("") + "</tr></thead><tbody>";
    shared.forEach(x => {
      h += `<tr><td><span class="linkish" data-var="${x.i}">${esc(x.v.name)}</span>${x.v.volatile ? ' <span class="chip">volatile</span>' : ""}</td>` + fns.map(f => {
        const k = x.m[f] || ""; const w = k.includes("W");
        return `<td style="text-align:center;font-weight:600;${w ? "background:#FBE7EA;color:#8B0A1F" : k ? "background:#F3F4F6" : ""}">${k}</td>`;
      }).join("") + "</tr>";
    });
    $("#r-view").innerHTML = h + "</tbody></table></div></div>";
    document.querySelectorAll("[data-var]").forEach(el => el.onclick = () => varGraph(+el.dataset.var));
  }
  function callGraph() {
    const defined = F.map((f, i) => [f, i]).filter(([f]) => f.defined);
    if (!defined.length) { $("#r-view").innerHTML = '<div class="empty">No functions.</div>'; return; }
    const depth = {};
    const roots = defined.filter(([f]) => !f.callers.length || f.entry || f.isr).map(([, i]) => i);
    const q = roots.map(r => [r, 0]);
    while (q.length) { const [i, d] = q.shift(); if (depth[i] !== undefined) continue; depth[i] = d; F[i].callees.forEach(c => { if (F[c] && F[c].defined) q.push([c, d + 1]); }); }
    defined.forEach(([, i]) => { if (depth[i] === undefined) depth[i] = 0; });
    const cols = {}; Object.entries(depth).forEach(([i, d]) => (cols[d] = cols[d] || []).push(+i));
    const ncol = Math.max(...Object.keys(cols).map(Number)) + 1, maxRows = Math.max(...Object.values(cols).map(c => c.length));
    const cw = 190, gx = 60, rh = 50, W = ncol * (cw + gx) + 40, H = maxRows * rh + 40;
    const pos = {};
    Object.entries(cols).forEach(([d, list]) => list.sort((a, b) => fname(a).localeCompare(fname(b))).forEach((i, r) => pos[i] = [20 + d * (cw + gx), 20 + r * rh]));
    let s = `<svg viewBox="0 0 ${W} ${H}" width="${Math.max(W, 600)}" role="img" aria-label="Call graph">${DEFS}`;
    defined.forEach(([f, i]) => f.callees.forEach(c => { if (pos[c] && pos[i]) { const [x1, y1] = pos[i], [x2, y2] = pos[c]; s += x2 > x1 ? edge(x1 + cw, y1 + 20, x2, y2 + 20, F[i].isr ? "#C8102E" : "#9CA3AF") : `<path d="M${x1 + cw / 2} ${y1 + 40} C${x1 + cw / 2} ${y1 + 80} ${x2 + cw / 2} ${y2 + 80} ${x2 + cw / 2} ${y2 + 40}" fill="none" stroke="#C8102E" stroke-dasharray="4 3" marker-end="url(#arr)"/>`; } }));
    defined.forEach(([f, i]) => { if (!pos[i]) return; const [x, y] = pos[i]; s += node(x, y, cw, f.name, `${f.file.split("/").pop()} · ${fmtB(f.frame)}`, f.isr ? "#C8102E" : f.entry ? "#111" : "#fff", f.isr ? "#C8102E" : f.entry ? "#111" : "#D1D5DB", f.isr || f.entry ? "#fff" : null); });
    $("#r-view").innerHTML = `<div class="card"><h3 style="margin-top:0">Call graph</h3><p class="small muted">Left to right from entry points and interrupt handlers (red). Dashed red arrows go back up the chain (recursion). Library calls are hidden.</p><div class="graph-wrap">${s}</svg></div></div>`;
  }

  /* ---------- symbols ---------- */
  function renderSymbols() {
    let h = `<h2>Symbols</h2><p class="lead">Every variable, function and macro found in the project. Click a column to sort; click a name to see its relations.</p>
      <div class="toolbar"><button class="btn on" data-sym="vars">Variables (${V.length})</button><button class="btn" data-sym="fns">Functions (${F.filter(f => f.defined).length})</button><button class="btn" data-sym="macros">Macros (${D.macros.length})</button><button class="btn" data-sym="files">Files (${D.files.length})</button>
      <select id="s-class"><option value="">All classes</option>${Object.entries(D.storage_labels).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}<option value="const">Read-only (const)</option><option value="volatile">Volatile</option></select>
      <input type="search" id="s-q" placeholder="Filter by name, type or file…"></div><div id="s-table"></div>`;
    $("#page-symbols").innerHTML = h;
    let mode = "vars";
    const draw = () => symTable(mode, $("#s-q").value.toLowerCase(), $("#s-class").value);
    document.querySelectorAll("[data-sym]").forEach(b => b.onclick = () => { mode = b.dataset.sym; document.querySelectorAll("[data-sym]").forEach(x => x.classList.toggle("on", x === b)); $("#s-class").style.display = mode === "vars" ? "" : "none"; draw(); });
    $("#s-q").oninput = draw; $("#s-class").onchange = draw;
    draw();
  }
  function symTable(mode, q, cls) {
    let h = '<div class="scroll"><table id="sym-tbl">';
    if (mode === "vars") {
      h += '<thead><tr><th>Name</th><th>Class</th><th>Type</th><th class="num">Bytes</th><th>Section</th><th>Defined in</th><th>Function</th><th class="num">Readers</th><th class="num">Writers</th></tr></thead><tbody>';
      V.forEach((v, i) => {
        if (cls === "const" ? !v.const : cls === "volatile" ? !v.volatile : cls && v.storage !== cls) return;
        if (q && !(v.name + v.type + v.file).toLowerCase().includes(q)) return;
        const r = new Set(), w = new Set(); v.acc.forEach(([fi, k]) => { if (k !== "W") r.add(fi); if (k === "W" || k === "RW") w.add(fi); });
        h += `<tr><td><span class="linkish" data-v-i="${i}">${esc(v.name)}</span></td><td>${esc(v.label)}${v.volatile ? ' <span class="chip">volatile</span>' : ""}</td><td class="mono">${esc(v.type)}</td><td class="num">${v.size}</td><td>${esc(v.section)}</td><td class="small">${esc(v.file)}:${v.line}</td><td>${v.fn >= 0 ? esc(fname(v.fn)) : ""}</td><td class="num">${r.size}</td><td class="num">${w.size}</td></tr>`;
      });
    } else if (mode === "fns") {
      h += '<thead><tr><th>Name</th><th>Signature</th><th>File</th><th class="num">Lines</th><th class="num">v(G)</th><th class="num">Frame</th><th class="num">Worst stack</th><th class="num">Callers</th><th class="num">Callees</th><th>Flags</th></tr></thead><tbody>';
      F.forEach((f, i) => {
        if (!f.defined) return;
        if (q && !(f.name + f.file + f.sig).toLowerCase().includes(q)) return;
        h += `<tr><td><span class="linkish" data-f-i="${i}">${esc(f.name)}</span></td><td class="mono small">${esc(f.sig)}</td><td class="small">${esc(f.file)}:${f.line}</td><td class="num">${f.loc}</td><td class="num">${f.cc}</td><td class="num">${f.frame}</td><td class="num">${f.worst}</td><td class="num">${f.callers.length}</td><td class="num">${f.callees.length}</td><td>${f.isr ? '<span class="chip red">ISR</span>' : ""}${f.static ? '<span class="chip">static</span>' : ""}${f.rec ? '<span class="chip red">recursive</span>' : ""}</td></tr>`;
      });
    } else if (mode === "macros") {
      h += '<thead><tr><th>Name</th><th>Kind</th><th>Value</th><th>Defined in</th><th class="num">Expansions</th><th>Used by</th></tr></thead><tbody>';
      D.macros.forEach(m => {
        if (q && !(m.name + m.value + m.file).toLowerCase().includes(q)) return;
        h += `<tr><td class="mono">${esc(m.name)}${esc(m.params)}</td><td>${m.fl ? "function-like" : "object-like"}</td><td class="mono small">${esc(m.value)}</td><td class="small">${esc(m.file)}:${m.line}</td><td class="num">${m.uses}</td><td class="small">${m.users.slice(0, 8).map(fname).map(esc).join(", ")}${m.users.length > 8 ? "…" : ""}</td></tr>`;
      });
    } else {
      h += '<thead><tr><th>File</th><th>Kind</th><th class="num">Lines</th><th class="num">Code lines</th><th class="num">.data</th><th class="num">.bss</th><th class="num">.rodata</th><th class="num">Max frame</th><th>Parse</th></tr></thead><tbody>';
      D.files.forEach(f => {
        if (q && !f.path.toLowerCase().includes(q)) return;
        h += `<tr><td>${esc(f.path)}</td><td>${f.is_header ? "header" : "source"}</td><td class="num">${f.lines}</td><td class="num">${f.code_lines}</td><td class="num">${f.data}</td><td class="num">${f.bss}</td><td class="num">${f.rodata}</td><td class="num">${f.max_stack_frame}</td><td>${f.errors ? `<span class="chip red" title="${esc(f.diagnostics.join("\n"))}">${f.errors} errors</span>` : f.is_header || f.parsed ? '<span class="chip">ok</span>' : ""}</td></tr>`;
      });
    }
    $("#s-table").innerHTML = h + "</tbody></table></div>";
    sortable($("#sym-tbl"));
    document.querySelectorAll("[data-v-i]").forEach(el => el.onclick = () => { show("relations"); varGraph(+el.dataset.vI); });
    document.querySelectorAll("[data-f-i]").forEach(el => el.onclick = () => { show("relations"); fnGraph(+el.dataset.fI); });
  }

  /* ---------- tasks & timing ---------- */
  function renderSystem() {
    const Y = D.system || {}, O = Y.os, Tm = Y.timing, A = Y.arxml;
    let h = '<h2>Tasks, cores and timing</h2><p class="lead">Which task or interrupt runs which code, on which core, with how much stack, and a rough run-time estimate per function.</p>';
    if (O && (O.tasks.length || O.isrs.length)) {
      h += `<div class="card"><h3 style="margin-top:0">Tasks and interrupts</h3><p class="small muted" style="margin-top:0">Found in: ${esc((O.sources || []).join(", ") || "ISR name patterns only")}. ${O.cores && O.cores.length > 1 ? `Multicore: cores ${O.cores.join(", ")}.` : ""}</p><table><thead><tr><th>Name</th><th>Kind</th><th>Entry function</th><th class="num">Priority</th><th class="num">Core</th><th class="num">Stack given</th><th class="num">Stack needed</th><th class="num">Functions reached</th><th class="num">Run time (est.)</th></tr></thead><tbody>` +
        O.tasks.map(t => sysRow(t, "Task")).join("") + O.isrs.map(t => sysRow(t, "ISR")).join("") + "</tbody></table></div>";
    } else {
      h += '<div class="card small muted">No RTOS tasks found. Add a proanaly_os.json (tasks with entry, priority, core, stack_bytes), an OSEK/AUTOSAR .oil file, or use FreeRTOS xTaskCreate calls so ProAnaly can check races between tasks and cores and per-task stacks.</div>';
    }
    if (Tm) {
      const rows = Tm.functions.filter(r => r.function >= 0).slice(0, 40);
      h += `<div class="card"><h3 style="margin-top:0">Run-time estimate</h3><p class="small muted" style="margin-top:0">Statements × loop iterations, callees added. ${Tm.cycles_per_statement} cycles per statement at ${Tm.cpu_mhz} MHz (set in the profile). Interrupt budget ${Tm.isr_budget_us ? Tm.isr_budget_us + " µs" : "not set"}. A ≥ sign means a loop count was unknown, so the real time can be higher. Use this to rank code, then measure on the target.</p>` +
        hbarT(rows.map(r => ({ label: F[r.function].name, v: r.us, c: r.isr ? "#C8102E" : "#111", unk: r.unknown })), Tm.isr_budget_us) + "</div>";
    }
    if (A && A.swcs && A.swcs.length) {
      h += `<div class="card"><h3 style="margin-top:0">AUTOSAR components (ARXML)</h3><p class="small muted" style="margin-top:0">${A.files.map(esc).join(", ")}</p>`;
      A.swcs.forEach(sw => {
        h += `<h4>${esc(sw.name)} <span class="chip">${esc(sw.kind.replace("-SW-COMPONENT-TYPE", "").toLowerCase())}</span></h4><table><thead><tr><th>Port</th><th>Direction</th><th>Interface</th><th>Data elements</th></tr></thead><tbody>` +
          sw.ports.map(p => `<tr><td>${esc(p.name)}</td><td>${p.dir === "P" ? "provided (P)" : p.dir === "R" ? "required (R)" : "PR"}</td><td>${esc(p.interface)}</td><td class="small">${p.elements.map(e => `${esc(e.name)}: ${esc(e.type)}${e.size ? " (" + e.size + " B)" : ""}`).join(", ")}</td></tr>`).join("") +
          '</tbody></table><div class="small" style="margin-top:6px">Runnables: ' + sw.runnables.map(r => `<span class="chip ${r.function < 0 ? "red" : ""}">${esc(r.name)} → ${esc(r.symbol)}${r.function < 0 ? " (missing)" : ""}</span>`).join("") + "</div>";
      });
      h += (A.errors || []).map(e => `<div class="small muted">${esc(e)}</div>`).join("") + "</div>";
    }
    $("#page-system").innerHTML = h;
  }
  function sysRow(t, kind) {
    const f = t.entry >= 0 ? F[t.entry] : null;
    const need = t.worst_stack, over = t.stack_bytes && need != null && need > t.stack_bytes;
    const us = f && f.cost != null && D.system.timing ? (f.cost * D.system.timing.us_per_statement).toFixed(1) + " µs" : "";
    return `<tr><td><b>${esc(t.name)}</b></td><td>${kind === "ISR" ? '<span class="chip red">ISR</span>' : "Task"}</td><td>${f ? esc(f.name) : '<span class="muted">not found</span>'}</td><td class="num">${t.priority ?? ""}</td><td class="num">${t.core ?? ""}</td><td class="num">${t.stack_bytes ? fmtB(t.stack_bytes) : ""}</td><td class="num"${over ? ' style="color:#C8102E;font-weight:600"' : ""}>${need != null ? fmtB(need) : ""}</td><td class="num">${t.reach || ""}</td><td class="num">${f && f.cost_unknown ? "≥ " : ""}${us}</td></tr>`;
  }
  function hbarT(items, budget) {
    if (!items.length) return '<div class="muted">No functions.</div>';
    const W = 820, lw = 220, rh = 18, gap = 5, max = Math.max(budget || 0, ...items.map(i => i.v), 0.001);
    const H = items.length * (rh + gap) + 24, sc = v => v / max * (W - lw - 90);
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="Run-time estimate">`;
    items.forEach((it, i) => {
      const y = i * (rh + gap) + 4;
      s += `<text x="${lw - 8}" y="${y + 13}" text-anchor="end" font-size="12" fill="#111">${esc(it.label.slice(0, 32))}</text><rect x="${lw}" y="${y}" width="${Math.max(sc(it.v), 1)}" height="${rh}" fill="${it.c}"/><text x="${lw + Math.max(sc(it.v), 1) + 6}" y="${y + 13}" font-size="11" fill="#4B5563">${it.unk ? "≥ " : ""}${it.v.toFixed(2)} µs</text>`;
    });
    if (budget) { const lx = lw + sc(budget); s += `<line x1="${lx}" x2="${lx}" y1="0" y2="${H - 18}" stroke="#C8102E" stroke-dasharray="4 3"/><text x="${lx}" y="${H - 4}" text-anchor="middle" font-size="11" fill="#C8102E">ISR budget</text>`; }
    return s + "</svg>";
  }

  /* ---------- compliance ---------- */
  function renderCompliance() {
    const C = D.compliance;
    let h = '<h2>MISRA C:2012 compliance summary</h2>';
    if (!C) { $("#page-compliance").innerHTML = h + '<div class="empty">Press <b>Analyze</b> to build the compliance summary.</div>'; return; }
    h += `<p class="lead">${esc(C.note)} Suppressed findings with a reason count as recorded deviations.</p>`;
    h += '<div class="tiles">' + ["Mandatory", "Required", "Advisory"].map(k => { const c = C.counts[k]; return tile(k, `${c.compliant + c.deviated} / ${c.total}`, `${c.violated} violated · ${c.deviated} deviated`, c.violated > 0 && k !== "Advisory"); }).join("") +
      tile("Overall", C.compliant ? "Compliant" : "Not compliant", "for the guidelines checked", !C.compliant) + "</div>";
    h += '<div class="scroll"><table id="cmp-tbl"><thead><tr><th>Guideline</th><th>Category</th><th>Status</th><th class="num">Violations</th><th class="num">Deviations</th><th>Checked by</th><th>Deviation reasons</th></tr></thead><tbody>' +
      C.rows.map(r => `<tr><td>${esc(r.guideline)}</td><td>${esc(r.category)}</td><td>${r.status === "Violated" ? '<span class="chip red">Violated</span>' : r.status === "Deviated" ? '<span class="chip">Deviated</span>' : '<span class="chip black">Compliant</span>'}${r.note ? `<div class="small muted">${esc(r.note)}</div>` : ""}</td><td class="num">${r.violations}</td><td class="num">${r.deviations}</td><td class="small">${r.checked_by.map(esc).join(", ")}</td><td class="small">${r.deviation_reasons.map(esc).join("; ")}</td></tr>`).join("") + "</tbody></table></div>";
    $("#page-compliance").innerHTML = h;
    sortable($("#cmp-tbl"));
  }

  /* ---------- recommendations ---------- */
  function renderRecs() {
    let h = `<h2>Safety measures</h2><p class="lead">A hardening plan chosen from what the analysis found, most urgent first. Each finding also carries its own fix in the Analysis tab.</p>`;
    if (!D.meta.analyzed) h += '<div class="empty">Press <b>Analyze</b> to get recommendations.</div>';
    D.recommendations.forEach(r => {
      h += `<div class="rec"><h4>${badge(r.priority)} ${esc(r.title)}${r.findings ? ` <span class="chip">${r.findings} finding${r.findings > 1 ? "s" : ""}</span>` : ""}</h4><div class="muted small">${esc(r.why)}</div><ul>${r.steps.map(s => `<li>${esc(s)}</li>`).join("")}</ul>${r.rules.length ? `<div style="margin-top:6px">${r.rules.map(x => `<span class="chip">${x}</span>`).join("")}</div>` : ""}</div>`;
    });
    h += '<h3>Rules and standards</h3><div class="scroll"><table><thead><tr><th>Rule</th><th>Check</th><th>Default severity</th><th>MISRA C:2012</th><th>CERT C</th><th>ISO 26262-6 / AUTOSAR</th></tr></thead><tbody>' +
      D.rules.map(r => `<tr><td class="mono">${r.id}</td><td>${esc(r.title)}</td><td>${badge(r.severity)}</td><td class="small">${esc(r.refs["MISRA C:2012"] || "")}</td><td class="small">${esc(r.refs["CERT C"] || "")}</td><td class="small">${esc(r.refs["ISO 26262-6"] || r.refs["AUTOSAR"] || r.refs["AUTOSAR OS"] || "")}</td></tr>`).join("") + "</tbody></table></div>";
    h += '<p class="small muted">ProAnaly cites rule numbers only. It finds likely defects; it is not a qualified tool under ISO 26262-8 and does not replace a qualified MISRA checker.</p>';
    $("#page-recommendations").innerHTML = h;
  }

  const RENDER = { overview: renderOverview, findings: renderFindings, memory: renderMemory, relations: renderRelations, symbols: renderSymbols, system: renderSystem, compliance: renderCompliance, recommendations: renderRecs };
  init();
})();
