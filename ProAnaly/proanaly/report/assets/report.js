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
    ["symbols", "Symbols"], ["system", "Tasks & timing"], ["architecture", "ASIL & trace"], ["quality", "Metrics"], ["impact", "Change impact"],
    ["timeline", "Timeline & WCET"], ["code", "Code"], ["compliance", "Compliance"], ["recommendations", "Safety measures"]];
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
        <div class="body"><div class="msg">${esc(f.message)}</div>${codeBlock(f.file, f.line)}${D.sources[f.file] && !PRINT ? `<div class="small"><span class="linkish" data-code="${esc(f.file)}" data-code-line="${f.line}">Open in code view</span></div>` : ""}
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

/* ---------- ASIL, freedom from interference and traceability ---------- */
  const LVORDER = ["D", "C", "B", "A", "QM"];
  const LVCOL = { D: "#C8102E", C: "#8B0A1F", B: "#111111", A: "#4B5563", QM: "#9CA3AF" };
  const lvName = l => l === "QM" ? "QM" : "ASIL " + l;
  const fnLink = i => i >= 0 && F[i] ? `<span class="linkish" data-fnname="${esc(F[i].name)}">${esc(F[i].name)}</span>` : "?";
  function countRules(prefix) { return D.findings.filter(f => !f.suppressed && f.rule.startsWith(prefix)).length; }
  function bindLinks(root) {
    root.querySelectorAll("[data-fnname]").forEach(el => el.onclick = () => window.proanalyShowFn(el.dataset.fnname.replace(/ \(.*\)$/, "")));
    root.querySelectorAll("[data-varname]").forEach(el => el.onclick = () => window.proanalyShowVar(el.dataset.varname));
    root.querySelectorAll("[data-code]").forEach(el => el.onclick = () => window.proanalyCode(el.dataset.code, +el.dataset.codeLine || 1));
    root.querySelectorAll("[data-finding]").forEach(el => el.onclick = () => window.proanalyOpenFinding(+el.dataset.finding));
  }
  function asilDiagram(A) {
    const levels = LVORDER.filter(l => A.levels[l]);
    if (levels.length < 2 && !A.calls.length) return "";
    const involved = {};
    A.calls.forEach(c => { involved[c.from] = 1; involved[c.to] = 1; });
    const cols = levels.map(l => Object.keys(A.fn_asil).filter(i => A.fn_asil[i] === l && (involved[i] || F[i].entry || F[i].isr)).slice(0, 14).map(Number));
    const cw = 210, bw = 170, bh = 26, gap = 10, top = 40;
    const H = top + Math.max(1, ...cols.map(c => c.length)) * (bh + gap) + 60, W = levels.length * cw + 20;
    const pos = {};
    let nodes = "";
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="Calls across ASIL levels"><defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0L10,5L0,10z" fill="#4B5563"/></marker><marker id="ahr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0L10,5L0,10z" fill="#C8102E"/></marker></defs>`;
    levels.forEach((l, ci) => {
      const x = 10 + ci * cw;
      s += `<rect x="${x}" y="4" width="${cw - 20}" height="${H - 8}" rx="8" fill="${ci % 2 ? "#FAFAFA" : "#F3F4F6"}" stroke="#E5E7EB"/><text x="${x + (cw - 20) / 2}" y="26" text-anchor="middle" font-size="13" font-weight="700" fill="${LVCOL[l]}">${lvName(l)}</text>`;
      cols[ci].forEach((fi, ri) => {
        const y = top + ri * (bh + gap), bx = x + (cw - 20 - bw) / 2;
        pos[fi] = { x: bx, y, l: ci };
        nodes += `<g class="node" data-fnname="${esc(F[fi].name)}" style="cursor:pointer"><rect x="${bx}" y="${y}" width="${bw}" height="${bh}" rx="5" fill="#fff" stroke="${LVCOL[l]}"/><text x="${bx + bw / 2}" y="${y + 17}" text-anchor="middle" font-size="11.5">${esc(F[fi].name.length > 24 ? F[fi].name.slice(0, 23) + "…" : F[fi].name)}</text></g>`;
      });
    });
    A.calls.forEach(c => {
      const a = pos[c.from], b = pos[c.to];
      if (!a || !b) return;
      const down = LVORDER.indexOf(A.fn_asil[c.from]) < LVORDER.indexOf(A.fn_asil[c.to]);
      let d;
      if (Math.abs(a.l - b.l) > 1) {
        const x1 = a.x + bw / 2, x2 = b.x + bw / 2, yb = H - 14;
        d = `M${x1},${a.y + bh} C${x1},${yb} ${x2},${yb} ${x2},${b.y + bh}`;
      } else {
        const x1 = a.l < b.l ? a.x + bw : a.x, x2 = a.l < b.l ? b.x : b.x + bw;
        d = `M${x1},${a.y + bh / 2} C${(x1 + x2) / 2},${a.y + bh / 2} ${(x1 + x2) / 2},${b.y + bh / 2} ${x2},${b.y + bh / 2}`;
      }
      s += `<path d="${d}" fill="none" stroke="${down ? "#C8102E" : "#4B5563"}" stroke-width="${down ? 2 : 1.2}" ${down ? "" : 'stroke-dasharray="4 3"'} marker-end="url(#${down ? "ahr" : "ah"})"><title>${esc(F[c.from].name)} → ${esc(F[c.to].name)}</title></path>`;
    });
    return s + nodes + "</svg>";
  }
  function renderArchitecture() {
    const S = D.safety || {}, el = $("#page-architecture");
    let h = "<h2>ASIL, freedom from interference and traceability</h2>";
    if (!S.asil && !S.trace && !S.bus && !S.taint) {
      el.innerHTML = h + '<div class="empty">No ASIL allocation, requirements, CAN database or SVD file found.<br>Add <b>proanaly_asil.json</b> or <b>@asil D</b> comments, a linker script (<b>*.ld</b>), <b>requirements.csv</b>, <b>*.dbc</b> or <b>*.svd</b> to the project and analyze again.</div>';
      return;
    }
    h += '<div class="tiles">' + tile("Interference (FFI)", countRules("FFI-"), "lower ASIL writing or called by higher", countRules("FFI-") > 0) +
      tile("Untrusted input (SEC)", countRules("SEC-"), `${S.taint ? S.taint.variables : 0} variables carry bus data`, countRules("SEC-") > 0) +
      tile("CAN / registers", countRules("CAN-") + countRules("SVD-"), S.bus ? `${S.bus.messages.length} CAN messages · ${S.bus.peripherals.length} peripherals` : "no DBC / SVD", countRules("CAN-") + countRules("SVD-") > 0) +
      tile("Traceability", S.trace ? S.trace.requirements.length : 0, S.trace ? `${S.trace.tags} tags · ${countRules("TRC-")} gaps` : "no requirement ids", countRules("TRC-") > 0) + "</div>";
    if (S.asil) {
      const A = S.asil;
      h += `<h3>ASIL allocation</h3><p class="small muted">From ${esc(A.config || "@asil comments")}${A.ld ? " · memory regions from " + esc(A.ld) : ""}${A.default ? " · default " + esc(lvName(A.default)) : ""}.</p>`;
      h += '<div class="tiles">' + LVORDER.filter(l => A.levels[l]).map(l => { const x = A.levels[l]; return `<div class="tile" style="border-top:4px solid ${LVCOL[l]}"><div class="k">${lvName(l)}</div><div class="v">${x.functions}</div><div class="s">functions · ${x.variables} variables · ${fmtB(x.bytes)} RAM · ${x.files.length} files</div></div>`; }).join("") + "</div>";
      const dia = asilDiagram(A);
      if (dia) h += `<div class="card"><b>Calls across ASIL levels</b> <span class="legend" style="display:inline-flex"><span><i style="background:#C8102E"></i>higher ASIL calls lower (interference risk)</span><span><i style="background:#4B5563"></i>lower calls higher (normal service use)</span></span><div class="graph-wrap" style="margin-top:8px">${dia}</div></div>`;
      if (A.regions.length) {
        const used = {};
        Object.entries(A.partitions).forEach(([l, r]) => { used[r] = (used[r] || 0) + ((A.levels[l] || {}).bytes || 0); });
        h += '<h3>Memory partitions</h3><table><thead><tr><th>Region</th><th>Start</th><th class="num">Size</th><th>ASIL</th><th>Used by that ASIL (est.)</th></tr></thead><tbody>' +
          A.regions.map(r => { const lv = Object.keys(A.partitions).filter(k => A.partitions[k] === r.name); const u = used[r.name] || 0; const pct = r.length ? Math.min(100, u / r.length * 100) : 0;
            return `<tr><td class="mono">${esc(r.name)}</td><td class="mono">0x${r.origin.toString(16).toUpperCase().padStart(8, "0")}</td><td class="num">${fmtB(r.length)}</td><td>${lv.map(l => `<span class="chip" style="border-color:${LVCOL[l]}">${lvName(l)}</span>`).join("")}</td><td style="min-width:180px">${lv.length ? `<div class="bar-track"><div class="bar-fill${u > r.length ? " over" : ""}" style="width:${pct.toFixed(1)}%"></div></div><span class="small muted">${fmtB(u)}</span>` : ""}</td></tr>`; }).join("") + "</tbody></table>";
      }
    }
    if (S.taint && S.taint.items.length) {
      h += `<h3>Untrusted data (ISO/SAE 21434)</h3><p class="small muted">Variables that can hold bytes received from a bus or a diagnostic tester. Every use as an index, copy length or loop bound needs a range check.</p><div class="scroll" style="max-height:320px"><table><thead><tr><th>Variable</th><th>Function</th><th>Comes from</th><th>Path</th></tr></thead><tbody>` +
        S.taint.items.map(t => `<tr><td class="mono">${esc(t.var)}</td><td>${t.function ? `<span class="linkish" data-fnname="${esc(t.function)}">${esc(t.function)}</span>` : "file scope"}</td><td class="small">${esc(t.origin)}</td><td class="small muted">${esc((t.via || []).filter((v, i, a) => v && v !== a[i - 1]).join(" → "))}</td></tr>`).join("") + "</tbody></table></div>";
    }
    if (S.trace) {
      const T = S.trace;
      h += `<h3>Requirements traceability</h3><p class="small muted">${T.file ? "Requirement list: " + esc(T.file) + " · " : ""}${T.requirements.length} requirements · ${T.untraced.length} functions without a requirement id.</p>`;
      h += '<div class="scroll" style="max-height:420px"><table id="trc-tbl"><thead><tr><th>Requirement</th><th>Title</th><th>ASIL</th><th>Implemented in</th><th>Status</th><th class="num">Open findings</th></tr></thead><tbody>' +
        T.requirements.map(r => { const below = r.asil && r.fn_asil.some(l => LVORDER.indexOf(l) > LVORDER.indexOf((r.asil || "").toUpperCase()));
          const st = !r.files.length ? '<span class="chip red">No code</span>' : below ? '<span class="chip red">Below ASIL</span>' : !r.listed && T.file ? '<span class="chip">Not in list</span>' : '<span class="chip black">Implemented</span>';
          return `<tr><td class="mono">${esc(r.id)}</td><td>${esc(r.title || "")}</td><td>${esc(r.asil || "")}</td><td>${r.functions.map(fnLink).join(", ") || `<span class="small muted">${esc(r.files.join(", "))}</span>`}</td><td>${st}</td><td class="num">${r.findings}</td></tr>`; }).join("") + "</tbody></table></div>";
    }
    if (S.bus) {
      const B = S.bus;
      if (B.messages.length) h += `<h3>CAN database</h3><p class="small muted">${esc(B.dbc.join(", "))}</p><div class="scroll" style="max-height:320px"><table><thead><tr><th>Message</th><th class="num">ID</th><th class="num">DLC</th><th>Sender</th><th>Signals</th></tr></thead><tbody>` +
        B.messages.map(m => `<tr><td class="mono">${esc(m.name)}</td><td class="num">0x${m.id.toString(16).toUpperCase()}</td><td class="num">${m.dlc}</td><td>${esc(m.sender)}</td><td class="small">${m.signals.map(g => `${esc(g.name)} <span class="muted">${g.length} bit${g.signed ? " signed" : ""}${g.unit ? " " + esc(g.unit) : ""}</span>`).join(" · ")}</td></tr>`).join("") + "</tbody></table></div>";
      if (B.svd) h += `<h3>Peripheral registers</h3><p class="small muted">${esc(B.device)} from ${esc(B.svd)} · ${B.peripherals.length} peripherals · ${B.reg_accesses} register accesses checked in the code.</p>`;
    }
    el.innerHTML = h;
    bindLinks(el);
    if ($("#trc-tbl")) sortable($("#trc-tbl"));
  }

  /* ---------- HIS metrics, duplicates and struct layout ---------- */
  const HISK = ["STCYC", "CALLING", "CALLS", "PARAM", "STMT", "LEVEL", "RETURN", "GOTO"];
  function radar(vals, lim, title) {
    const R = 120, cx = 170, cy = 150, n = HISK.length;
    const pt = (i, r) => [cx + r * Math.sin(2 * Math.PI * i / n), cy - r * Math.cos(2 * Math.PI * i / n)];
    const norm = k => { const l = lim[k] || 1; return Math.min(2, (vals[k] || 0) / (l || 1)); };
    let s = `<svg viewBox="0 0 340 300" width="340" role="img" aria-label="${esc(title)}">`;
    [0.5, 1, 1.5, 2].forEach(f => { s += `<polygon points="${HISK.map((k, i) => pt(i, R * f / 2).join(",")).join(" ")}" fill="none" stroke="${f === 1 ? "#C8102E" : "#E5E7EB"}" ${f === 1 ? 'stroke-dasharray="4 3"' : ""}/>`; });
    HISK.forEach((k, i) => { const [x, y] = pt(i, R + 16); const [lx, ly] = pt(i, R); s += `<line x1="${cx}" y1="${cy}" x2="${lx}" y2="${ly}" stroke="#E5E7EB"/><text x="${x}" y="${y + 4}" text-anchor="middle" font-size="11" fill="${(vals[k] || 0) > lim[k] ? "#C8102E" : "#4B5563"}" font-weight="${(vals[k] || 0) > lim[k] ? 700 : 400}">${k} ${vals[k] ?? 0}</text>`; });
    s += `<polygon points="${HISK.map((k, i) => pt(i, R * norm(k) / 2).join(",")).join(" ")}" fill="rgba(17,17,17,.12)" stroke="#111" stroke-width="1.5"/>`;
    return s + "</svg>";
  }
  function layoutBar(st) {
    const W = 640, size = Math.max(1, st.size), sc = W / size;
    let s = `<svg viewBox="0 0 ${W + 2} 34" width="100%" style="max-width:${W + 2}px" role="img" aria-label="Layout of ${esc(st.name || st.type)}">`;
    (st.fields || []).forEach((f, i) => {
      const off = (f.offset_bits || 0) / 8, w = f.bitfield ? Math.max(1, (f.bits || 1) / 8) : (f.size || 0);
      s += `<rect x="${1 + off * sc}" y="2" width="${Math.max(1, w * sc - 1)}" height="22" fill="${i % 2 ? "#4B5563" : "#111"}"><title>${esc(f.name)}: offset ${off}, ${w} B (${esc(f.type)})</title></rect>`;
      if (w * sc > 40) s += `<text x="${1 + off * sc + 4}" y="17" font-size="10.5" fill="#fff">${esc(f.name.length > w * sc / 7 ? f.name.slice(0, Math.floor(w * sc / 7)) : f.name)}</text>`;
    });
    (st.holes || []).forEach(hl => { s += `<rect x="${1 + hl.offset * sc}" y="2" width="${Math.max(1, hl.bytes * sc - 1)}" height="22" fill="#FDE8EB" stroke="#C8102E" stroke-dasharray="3 2"><title>${hl.bytes} B padding ${esc(hl.after)}</title></rect>`; });
    s += `<text x="1" y="33" font-size="10" fill="#6B7280">0</text><text x="${W}" y="33" font-size="10" fill="#6B7280" text-anchor="end">${st.size} B</text>`;
    return s + "</svg>";
  }
  function renderQuality() {
    const Q = D.quality, el = $("#page-quality");
    let h = "<h2>HIS metrics, duplicate code and struct layout</h2>";
    if (!Q) { el.innerHTML = h + '<div class="empty">Press <b>Analyze</b> to compute the metrics.</div>'; return; }
    const over = Q.functions.filter(f => f.over.length);
    h += '<div class="tiles">' + tile("Functions over a limit", over.length, `of ${Q.functions.length} functions`, over.length > 0) +
      tile("Duplicate blocks", Q.duplicates.length, Q.duplicates.length ? `${Q.duplicates.reduce((a, d) => a + d.lines, 0)} lines` : "none found", Q.duplicates.length > 0) +
      tile("Unreachable code", countRules("STR-07"), "statements after return / break", countRules("STR-07") > 0) +
      tile("Padding saving", fmtB(Q.layouts.reduce((a, s) => a + (s.saving || 0), 0)), `${Q.layouts.filter(s => s.best).length} structs can be reordered`) + "</div>";
    const sorted = Q.functions.slice().sort((a, b) => b.over.length - a.over.length || b.values.STCYC - a.values.STCYC);
    h += `<div class="grid2"><div class="card"><b>Metric profile</b> <select id="his-sel">${sorted.map((f, i) => `<option value="${i}">${esc(f.name)}${f.over.length ? " (" + f.over.length + " over)" : ""}</option>`).join("")}</select><div id="his-radar"></div><div class="small muted">The dashed red ring is the HIS limit; points outside it break the limit.</div></div>`;
    h += `<div class="card"><b>HIS limits used</b><div class="kv" style="margin-top:8px">${Object.entries(Q.limits).map(([k, v]) => `<div>${k}</div><div>${k === "COMF" ? "≥ " : "≤ "}${v}</div>`).join("")}</div></div></div>`;
    h += '<h3>Functions</h3><div class="scroll" style="max-height:420px"><table id="his-tbl"><thead><tr><th>Function</th><th>File</th>' + HISK.map(k => `<th class="num">${k}</th>`).join("") + "</tr></thead><tbody>" +
      sorted.map(f => `<tr><td>${fnLink(f.fn)}</td><td class="small">${esc(f.file)}:${f.line}</td>${HISK.map(k => `<td class="num" style="${f.values[k] > Q.limits[k] ? "color:#C8102E;font-weight:700;background:#FDE8EB" : ""}">${f.values[k]}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>";
    h += '<h3>Comment density per file</h3><table><thead><tr><th>File</th><th class="num">Comment lines</th><th class="num">Code lines</th><th class="num">COMF</th></tr></thead><tbody>' +
      Q.files.map(f => `<tr><td>${esc(f.file)}</td><td class="num">${f.comment_lines}</td><td class="num">${f.code_lines}</td><td class="num" style="${f.low ? "color:#C8102E;font-weight:700" : ""}">${f.COMF}</td></tr>`).join("") + "</tbody></table>";
    h += "<h3>Duplicate code</h3>" + (Q.duplicates.length ? '<table><thead><tr><th>Function</th><th>Same lines as</th><th class="num">Lines</th></tr></thead><tbody>' +
      Q.duplicates.map(d => `<tr><td>${fnLink(d.b)} <span class="small muted">${esc(d.b_file)}:${d.b_line}</span></td><td>${fnLink(d.a)} <span class="small muted">${esc(d.a_file)}:${d.a_line}</span></td><td class="num">${d.lines}</td></tr>`).join("") + "</tbody></table>" : '<div class="empty">No duplicated blocks of 5 or more lines.</div>');
    h += '<h3>Struct layout</h3><div class="legend"><span><i style="background:#111"></i>field</span><span><i style="background:#FDE8EB;border:1px dashed #C8102E"></i>padding</span></div>';
    const lays = Q.layouts.slice().sort((a, b) => (b.saving || 0) - (a.saving || 0) || b.padding - a.padding);
    h += lays.length ? lays.map(st => `<div class="card"><b class="mono">${esc(st.name || st.type)}</b> <span class="small muted">${esc(st.kind)} · ${st.size} B · align ${st.align}${st.packed ? " · packed" : ""} · ${esc(st.file)}:${st.line}${st.instances ? ` · ${st.instances} instance(s)` : ""}</span>${st.padding ? ` <span class="chip red">${st.padding} B padding</span>` : ""}<div style="margin-top:8px">${layoutBar(st)}</div>${st.best ? `<div class="small" style="margin-top:6px"><b>Better order:</b> <span class="mono">${st.best.order.map(esc).join(", ")}</span> → ${st.best.size} B${st.saving ? `, saves ${fmtB(st.saving)} in total` : ""}. Check that the layout is not fixed by a protocol or NvM block.</div>` : ""}${st.packed ? '<div class="small muted">Packed: fields may be unaligned, which is slow or faults on some CPUs.</div>' : ""}</div>`).join("") : '<div class="empty">No structs found.</div>';
    h += rangeSection();
    el.innerHTML = h;
    const draw = () => { const f = sorted[+$("#his-sel").value]; $("#his-radar").innerHTML = f ? radar(f.values, Q.limits, f.name) : ""; };
    if (sorted.length) { $("#his-sel").onchange = draw; draw(); }
    sortable($("#his-tbl"));
    bindLinks(el);
  }

  /* ---------- change impact ---------- */
  function renderImpact() {
    const I = D.impact, el = $("#page-impact");
    let h = "<h2>Change impact</h2>";
    if (!I) {
      el.innerHTML = h + (D.impact_error ? `<div class="empty" style="color:#C8102E">Change impact failed: ${esc(D.impact_error)}</div>` : "") + '<div class="empty">No base version given. Run <b>proanaly analyze . --impact-base HEAD~1</b> (a Git revision or a folder), or choose a base version on the Project page of the desktop app.</div>';
      return;
    }
    const Fn = I.functions, Vr = I.variables;
    h += `<p class="lead">Compared with ${esc(I.base)}. ${esc(I.summary)}.</p>`;
    h += '<div class="tiles">' + tile("Changed functions", Fn.changed.length, `${Fn.added.length} added · ${Fn.removed.length} removed`, Fn.changed.length > 0) +
      tile("Affected functions", I.affected, `${I.callers.length} callers · ${I.data_readers.length} data readers`) +
      tile("Tasks / ISRs to re-test", I.contexts.length, I.contexts.map(c => c.name).slice(0, 4).join(", ")) +
      tile("Changed data", Vr.changed.length + Vr.added.length, `${Vr.removed.length} removed`) +
      tile("New findings", I.findings.introduced.length, `${I.findings.fixed.length} fixed`, I.findings.introduced.length > 0) + "</div>";
    const row = (f, extra) => `<tr><td>${f.name ? `<span class="linkish" data-fnname="${esc(f.name)}">${esc(f.name)}</span>` : ""}</td><td class="small">${esc(f.file)}:${f.line}</td><td>${f.asil ? `<span class="chip">${esc(lvName(f.asil))}</span>` : ""}</td><td class="small">${extra || ""}</td></tr>`;
    h += '<div class="grid2"><div><h3>Changed code</h3><table><thead><tr><th>Function</th><th>Where</th><th>ASIL</th><th>Change</th></tr></thead><tbody>' +
      Fn.changed.map(f => row(f, '<span class="chip red">changed</span>')).join("") + Fn.added.map(f => row(f, '<span class="chip black">added</span>')).join("") + Fn.removed.map(f => row(f, '<span class="chip">removed</span>')).join("") +
      Vr.changed.concat(Vr.added).map(v => `<tr><td class="mono">${esc(v.name)}</td><td class="small">${esc(v.file)}:${v.line}</td><td></td><td class="small">data: ${esc(v.type)}</td></tr>`).join("") + "</tbody></table></div>";
    h += '<div><h3>Affected by the change</h3><table><thead><tr><th>Function</th><th>Where</th><th>ASIL</th><th>Why</th></tr></thead><tbody>' +
      I.callers.map(f => row(f, `calls changed code (${f.depth} level${f.depth > 1 ? "s" : ""} up)`)).join("") +
      I.data_readers.map(f => row(f, "reads " + f.via.map(esc).join(", "))).join("") + "</tbody></table></div></div>";
    if (I.contexts.length) h += '<h3>Tasks and interrupts to re-test</h3>' + I.contexts.map(c => `<div class="rec"><h4><span class="chip ${c.kind === "isr" ? "red" : "black"}">${c.kind.toUpperCase()}</span> ${esc(c.name)}</h4><div class="small">${c.functions.map(n => `<span class="linkish" data-fnname="${esc(n)}">${esc(n)}</span>`).join(", ")}</div></div>`).join("");
    const flist = (lst) => lst.length ? "<table>" + lst.map(f => `<tr><td>${badge(f.severity)}</td><td class="mono">${esc(f.rule)}</td><td class="small">${esc(f.file)}:${f.line}</td><td class="small">${esc(f.message)}</td></tr>`).join("") + "</table>" : '<div class="small muted">None.</div>';
    h += "<h3>New findings in the changed code</h3>" + flist(I.findings.introduced) + "<h3>Fixed since the base version</h3>" + flist(I.findings.fixed);
    el.innerHTML = h;
    bindLinks(el);
  }

  /* ---------- timeline & WCET ---------- */
  const fmtUs = v => v == null ? "" : v < 0 ? "∞" : v >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 1 : 2) + " ms" : (+v).toFixed(v < 10 ? 2 : 1) + " µs";
  function gantt(S, core, t0, t1) {
    const ents = S.entities.filter(e => e.core === core && e.periodic);
    if (!ents.length) return "";
    const W = 980, lw = 150, rh = 26, gap = 8, top = 22;
    const H = top + ents.length * (rh + gap) + 26, span = Math.max(t1 - t0, 1e-6), sx = t => lw + (t - t0) / span * (W - lw - 36);
    const row = {}; ents.forEach((e, i) => row[e.name] = top + i * (rh + gap));
    const hz = {}; S.hazards.forEach(h => hz[h.preempted + "|" + h.by] = h);
    let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="Schedule of core ${core}">`;
    const step = niceStep(span / 8);
    for (let t = Math.ceil(t0 / step) * step; t <= t1 + 1e-9; t += step) {
      s += `<line x1="${sx(t)}" x2="${sx(t)}" y1="${top - 6}" y2="${H - 22}" stroke="#E5E7EB"/><text x="${sx(t)}" y="${H - 8}" font-size="10.5" text-anchor="middle" fill="#6B7280">${fmtUs(t)}</text>`;
    }
    ents.forEach(e => {
      const y = row[e.name];
      s += `<text x="${lw - 8}" y="${y + rh / 2 + 4}" text-anchor="end" font-size="12" fill="#111">${e.kind === "isr" ? "⚡ " : ""}${esc(e.name.slice(0, 20))}</text><rect x="${lw}" y="${y}" width="${W - lw - 36}" height="${rh}" fill="#F7F7F8"/>`;
    });
    S.segments.forEach(g => {
      if (g.core !== core || g.end < t0 || g.start > t1 || row[g.name] == null) return;
      const a = sx(Math.max(g.start, t0)), b = sx(Math.min(g.end, t1));
      s += `<rect x="${a}" y="${row[g.name] + 3}" width="${Math.max(b - a, 0.8)}" height="${rh - 6}" fill="${g.kind === "isr" ? "#C8102E" : "#111"}"><title>${esc(g.name)} job ${g.job}: ${fmtUs(g.start)} – ${fmtUs(g.end)}</title></rect>`;
    });
    S.preemptions.forEach(p => {
      if (p.core !== core || p.time < t0 || p.time > t1 || row[p.preempted] == null) return;
      const h = hz[p.preempted + "|" + p.by], x = sx(p.time), y = row[p.preempted];
      s += `<path d="M${x - 5} ${y - 1} L${x + 5} ${y - 1} L${x} ${y + 7} Z" fill="${h ? "#C8102E" : "#9CA3AF"}" stroke="#fff" stroke-width=".8"><title>${esc(p.by)} preempts ${esc(p.preempted)} at ${fmtUs(p.time)}${h ? " – writes " + h.vars.map(esc).join(", ") : ""}</title></path>`;
    });
    S.misses.forEach(m => {
      if (m.core !== core || m.finish < t0 || m.finish > t1 || row[m.name] == null) return;
      const x = sx(m.finish), y = row[m.name] + rh / 2;
      s += `<g stroke="#C8102E" stroke-width="2.4"><line x1="${x - 6}" y1="${y - 6}" x2="${x + 6}" y2="${y + 6}"/><line x1="${x - 6}" y1="${y + 6}" x2="${x + 6}" y2="${y - 6}"/></g><title>${esc(m.name)} job ${m.job} finished at ${fmtUs(m.finish)}, deadline ${fmtUs(m.deadline)}</title>`;
      if (m.deadline >= t0) s += `<line x1="${sx(m.deadline)}" x2="${sx(m.deadline)}" y1="${row[m.name]}" y2="${row[m.name] + rh}" stroke="#C8102E" stroke-dasharray="3 2"/>`;
    });
    return s + "</svg>";
  }
  function niceStep(x) { const p = Math.pow(10, Math.floor(Math.log10(x || 1))); return [1, 2, 5, 10].map(m => m * p).find(v => v >= x) || p * 10; }
  function renderTimeline() {
    const T = D.timeline || {}, S = T.schedule, Wc = T.wcet, el = $("#page-timeline");
    let h = '<h2>Timeline and worst-case execution time</h2><p class="lead">How tasks and interrupts share each core under fixed-priority preemptive scheduling, whether every deadline holds, where a preemption can tear shared data, and how long each function can run in the compiled code.</p>';
    if (!S && !Wc) { el.innerHTML = h + '<div class="empty">No schedule or WCET data. Give periods in proanaly_os.json (period_ms, deadline_ms, wcet_us) for the timeline, and a linked .elf (--elf) for worst-case cycles from the machine code.</div>'; return; }
    if (S && !S.cores.some(c => c.rows.some(r => r.T))) {
      h += '<div class="card small muted">Tasks and interrupts were found, but none has a period. Add period_ms (and deadline_ms, wcet_us if known) per task and ISR in proanaly_os.json to simulate the schedule and check response times.</div>';
    }
    if (S && S.cores.some(c => c.rows.some(r => r.T))) {
      const rmb = c => { const n = c.rows.filter(r => r.T).length || 1; return n * (Math.pow(2, 1 / n) - 1); };
      const rows = S.cores.flatMap(c => c.rows), miss = rows.filter(r => !r.ok).length;
      h += '<div class="tiles">' + S.cores.map(c => tile(`Core ${c.core} load`, (c.utilization * 100).toFixed(1) + " %", c.utilization > 1 ? "overloaded" : c.utilization > rmb(c) ? `above the ${(rmb(c) * 100).toFixed(0)} % RM bound: see response times` : `within the ${(rmb(c) * 100).toFixed(0)} % RM bound`, c.utilization > 1)).join("") +
        tile("Deadlines at risk", miss, `of ${rows.filter(r => r.T).length} periodic tasks / ISRs`, miss > 0) +
        tile("Preemption hazards", S.hazards.length, `${S.preemptions.length} preemptions in ${fmtUs(S.horizon_us)}`, S.hazards.length > 0) + "</div>";
      const maxT = Math.max(...rows.map(r => r.T || 0), 1);
      const win0 = Math.min(S.horizon_us, maxT * 2);
      h += `<div class="card"><div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap"><b>Schedule</b><label class="small">Window <select id="tl-win">${[win0 / 4, win0 / 2, win0, S.horizon_us].filter((v, i, a) => v > 0 && a.indexOf(v) === i).map(v => `<option value="${v}"${v === win0 ? " selected" : ""}>${fmtUs(v)}</option>`).join("")}</select></label><label class="small">From <input id="tl-from" type="range" min="0" max="${Math.max(S.horizon_us - 1, 0)}" step="${niceStep(S.horizon_us / 200)}" value="0" style="vertical-align:middle;width:220px"> <span id="tl-from-v">0 µs</span></label></div>
        <div class="legend"><span><i style="background:#111"></i>task runs</span><span><i style="background:#C8102E"></i>interrupt runs</span><span><i style="background:#C8102E;clip-path:polygon(0 0,100% 0,50% 100%)"></i>preempted while the preempter writes shared data</span><span><i style="background:#9CA3AF;clip-path:polygon(0 0,100% 0,50% 100%)"></i>harmless preemption</span><span><b style="color:#C8102E">✕</b> deadline missed</span></div><div id="tl-gantt"></div>
        <div class="small muted">Simulated from time 0 with all offsets as configured, for ${fmtUs(S.horizon_us)} (the hyperperiod, capped). Execution times: configured wcet_us first, then machine-code WCET, then the source estimate.</div></div>`;
      h += "<h3>Response-time analysis</h3>" + S.cores.map(c => `<div class="card"><b>Core ${c.core}</b> <span class="small muted">utilization ${(c.utilization * 100).toFixed(1)} %</span><table style="margin-top:8px"><thead><tr><th>Task / ISR</th><th class="num">Priority</th><th class="num">C (WCET)</th><th>C from</th><th class="num">Period T</th><th class="num">Deadline D</th><th class="num">Worst response R</th><th>Result</th></tr></thead><tbody>` +
        c.rows.map(r => `<tr><td>${r.kind === "isr" ? '<span class="chip red">ISR</span> ' : ""}${r.entry >= 0 ? `<span class="linkish" data-fnname="${esc(F[r.entry].name)}">${esc(r.name)}</span>` : esc(r.name)}</td><td class="num">${r.priority ?? ""}</td><td class="num">${fmtUs(r.C)}</td><td class="small">${esc(r.C_source || "")}</td><td class="num">${r.T ? fmtUs(r.T) : '<span class="muted">sporadic</span>'}</td><td class="num">${r.D ? fmtUs(r.D) : r.T ? fmtUs(r.T) : ""}</td><td class="num"${r.ok ? "" : ' style="color:#C8102E;font-weight:700"'}>${r.R == null ? "" : fmtUs(r.R)}</td><td>${r.T ? (r.ok ? '<span class="chip">meets deadline</span>' : '<span class="chip red">can miss</span>') : ""}</td></tr>`).join("") + "</tbody></table></div>").join("");
      h += "<h3>Preemption hazards</h3>" + (S.hazards.length ? S.hazards.map(z => `<div class="rec"><h4><span class="chip red">${z.count}×</span> ${esc(z.by)} preempts ${esc(z.preempted)} <span class="small muted">core ${z.core}, first at ${fmtUs(z.first)}</span></h4><div class="small">${esc(z.by)} writes ${z.vars.map(v => `<span class="linkish mono" data-varname="${esc(v)}">${esc(v)}</span>`).join(", ")} while ${esc(z.preempted)} is using ${z.vars.length > 1 ? "them" : "it"}. Protect the access in ${esc(z.preempted)} with a critical section (SuspendAllInterrupts / taskENTER_CRITICAL), copy the data atomically, or move the update into one context.</div></div>`).join("") : '<div class="empty">No preemption touches data the preempted code is using.</div>');
    }
    if (Wc) {
      h += "<h3>Worst-case execution time from the machine code</h3>";
      if (Wc.error) h += `<div class="empty">${esc(Wc.error)}</div>`;
      else {
        const top = Wc.functions.slice(0, 30), mx = Math.max(...top.map(r => Math.max(r.us || 0, r.estimate_us || 0)), 0.001);
        h += `<p class="small muted">${esc(Wc.elf)} · ${esc(Wc.arch)} · ${Wc.cpu_mhz} MHz · ${Wc.wait_states} flash wait state(s). Longest path through each function's control flow graph, loops multiplied by the bounds found in the source, callees added. Exact means no unknown loop bound, indirect call or recursion.</p>`;
        h += '<div class="legend"><span><i style="background:#111"></i>machine code WCET</span><span><i style="background:#D1D5DB"></i>source estimate</span></div>';
        h += '<div class="scroll" style="max-height:520px"><table id="wcet-tbl"><thead><tr><th>Function</th><th class="num">Cycles</th><th class="num">Time</th><th style="width:220px">vs estimate</th><th class="num">Code</th><th class="num">Loops</th><th>Bounds</th><th>Notes</th></tr></thead><tbody>' +
          Wc.functions.map(r => `<tr><td>${r.function >= 0 ? fnLink(r.function) : esc(r.name)}</td><td class="num">${r.cycles}</td><td class="num" data-v="${r.us || 0}">${fmtUs(r.us)}</td><td data-v="${r.us || 0}"><svg width="210" height="18"><rect x="0" y="2" width="${(r.estimate_us || 0) / mx * 200}" height="6" fill="#D1D5DB"/><rect x="0" y="10" width="${Math.max((r.us || 0) / mx * 200, 1)}" height="6" fill="#111"/></svg></td><td class="num" data-v="${r.bytes}">${fmtB(r.bytes)}</td><td class="num">${r.loops}</td><td class="small">${r.bounds.map(b => b == null ? "?" : b).join(", ")}</td><td class="small">${r.exact ? '<span class="chip">exact</span>' : r.notes.map(esc).join("; ")}</td></tr>`).join("") + "</tbody></table></div>";
      }
    }
    el.innerHTML = h;
    bindLinks(el);
    if (Wc && !Wc.error) sortable($("#wcet-tbl"));
    if (S && S.cores.some(c => c.rows.some(r => r.T))) {
      const draw = () => {
        const w = +$("#tl-win").value, from = Math.min(+$("#tl-from").value, Math.max(S.horizon_us - w, 0));
        $("#tl-from-v").textContent = fmtUs(from);
        $("#tl-gantt").innerHTML = S.cores.map(c => (S.cores.length > 1 ? `<div class="small" style="margin-top:8px"><b>Core ${c.core}</b></div>` : "") + gantt(S, c.core, from, from + w)).join("");
      };
      $("#tl-win").onchange = draw; $("#tl-from").oninput = draw; draw();
    }
  }
  function rangeSection() {
    const R = D.timeline && D.timeline.ranges;
    if (!R) return "";
    let h = `<h3>Value range proofs</h3><p class="small muted">Every array index is evaluated over the values its variables can take, following constants, masks, modulo, loop bounds and the arguments of every caller. A proven-safe access silences heuristic out-of-bounds alarms at that line; a proven out-of-bounds access is reported as RNG-01.</p>`;
    if (R.truncated) h += `<p class="small muted">Large project: the tables show every out-of-bounds and undecided access and the first ${R.truncated.safe_shown} proven-safe ones, and the first ${R.truncated.variables_shown} of ${R.truncated.variables} variable ranges. The full lists are in the JSON model.</p>`;
    h += '<div class="tiles">' + tile("Proven safe", R.safe, "accesses always in bounds") + tile("Proven out of bounds", R.unsafe, "RNG-01", R.unsafe > 0) + tile("Not decided", R.unknown, "value depends on inputs or pointers") + "</div>";
    const order = { unsafe: 0, unknown: 1, safe: 2 };
    h += '<div><div><b>Array accesses</b><div class="scroll" style="max-height:420px"><table><thead><tr><th>Where</th><th>Access</th><th class="num">Index range</th><th class="num">Size</th><th>Verdict</th></tr></thead><tbody>' +
      R.accesses.slice().sort((a, b) => order[a.verdict] - order[b.verdict]).map(x => `<tr><td class="small"><span class="linkish" data-code="${esc(x.file)}" data-code-line="${x.line}">${esc(x.file)}:${x.line}</span>${x.function ? "<br>" + esc(x.function) : ""}</td><td class="mono small">${esc(x.array || "")}[${esc(x.index || "")}]</td><td class="num">${x.range ? x.range[0] + " … " + x.range[1] : "?"}</td><td class="num">${x.length ?? ""}</td><td>${x.verdict === "safe" ? '<span class="chip">safe</span>' : x.verdict === "unsafe" ? '<span class="chip red">out of bounds</span>' : '<span class="chip">unknown</span>'}</td></tr>`).join("") + "</tbody></table></div></div>";
    h += '<div style="margin-top:14px"><b>Variable ranges</b><div class="scroll" style="max-height:380px"><table><thead><tr><th>Variable</th><th class="num">Range</th><th>From</th></tr></thead><tbody>' +
      R.variables.map(v => `<tr><td class="mono small">${esc(v.var)}${v.function ? ` <span class="muted">in ${esc(v.function)}</span>` : ""}</td><td class="num">${v.range[0]} … ${v.range[1]}</td><td class="small" style="overflow-wrap:anywhere">${v.sources.map(esc).join("; ")}</td></tr>`).join("") + "</tbody></table></div></div></div>";
    return h;
  }

  /* ---------- code view ---------- */
  const KNOWN = {};
  F.forEach(f => { if (f.defined) KNOWN[f.name.replace(/ \(.*\)$/, "")] = "f"; });
  V.forEach(v => { if (v.storage === "global" || v.storage === "file_static" || v.storage === "extern") KNOWN[v.name] = KNOWN[v.name] || "v"; });
  const KW = new Set("if else for while do switch case default break continue return goto sizeof typedef struct union enum static const volatile extern void inline register".split(" "));
  function codeLine(text) {
    let out = "", inComment = false;
    const parts = String(text).split(/(\/\/.*$|\/\*|\*\/|[A-Za-z_]\w*)/);
    parts.forEach(p => {
      if (p === undefined || p === "") return;
      if (inComment) { out += `<span class="cm">${esc(p)}</span>`; if (p === "*/") inComment = false; return; }
      if (p.startsWith("//")) { out += `<span class="cm">${esc(p)}</span>`; return; }
      if (p === "/*") { inComment = true; out += `<span class="cm">${esc(p)}</span>`; return; }
      if (/^[A-Za-z_]\w*$/.test(p)) {
        if (KW.has(p)) out += `<b>${p}</b>`;
        else if (KNOWN[p] === "f") out += `<span class="linkish" data-fnname="${esc(p)}" title="Show callers and callees">${esc(p)}</span>`;
        else if (KNOWN[p] === "v") out += `<span class="linkish" data-varname="${esc(p)}" title="Show readers and writers">${esc(p)}</span>`;
        else out += esc(p);
        return;
      }
      out += esc(p);
    });
    return out;
  }
  let codeFile = null;
  function renderCode(file, line) {
    const el = $("#page-code");
    const files = Object.keys(D.sources).sort();
    if (PRINT) { el.innerHTML = '<h2>Code</h2><p class="small muted">The code view with inline findings is interactive: open the HTML report to use it.</p>'; return; }
    if (!files.length) { el.innerHTML = '<h2>Code</h2><div class="empty">No source text in this report.</div>'; return; }
    file = file || codeFile || params.get("file") || files.find(f => D.findings.some(x => x.file === f && !x.suppressed)) || files[0];
    line = line || +params.get("line") || 0;
    codeFile = file;
    const byFile = {};
    D.findings.forEach((f, i) => { if (!f.suppressed && f.file) { (byFile[f.file] = byFile[f.file] || []).push(i); } });
    let h = '<h2>Code</h2><div class="codeview"><div class="filelist"><input id="code-filter" placeholder="Filter files"><div id="code-files">' +
      files.map(f => { const n = (byFile[f] || []).length; return `<div class="cf${f === file ? " active" : ""}" data-cf="${esc(f)}" title="${esc(f)}">${esc(f)}${n ? ` <span class="chip red">${n}</span>` : ""}</div>`; }).join("") + "</div></div>";
    const src = D.sources[file] || [];
    const marks = {};
    (byFile[file] || []).forEach(i => { const f = D.findings[i]; (marks[f.line] = marks[f.line] || []).push(i); });
    h += `<div class="codepane"><div class="small muted" style="margin-bottom:6px">${esc(file)} · ${src.length} lines · ${(byFile[file] || []).length} findings · names in red underline link to the relation graph</div><pre class="code full">`;
    src.forEach((t, k) => {
      const n = k + 1, m = marks[n];
      const worst = m ? SEV.find(s => m.some(i => D.findings[i].severity === s)) : null;
      h += `<div id="L${n}" class="${m ? "mark sevl-" + worst : ""}${n === line ? " hl" : ""}"><span class="ln">${n}</span>${codeLine(t)}</div>`;
      if (m) h += m.map(i => { const f = D.findings[i]; return `<div class="inline-f sevl-${f.severity}">${badge(f.severity)} <span class="mono">${f.rule}</span> <span class="linkish" data-finding="${i}">${esc(f.title)}</span>: ${esc(f.message.length > 220 ? f.message.slice(0, 219) + "…" : f.message)}</div>`; }).join("");
    });
    h += "</pre></div></div>";
    el.innerHTML = h;
    el.querySelectorAll("[data-cf]").forEach(d => d.onclick = () => renderCode(d.dataset.cf, 0));
    $("#code-filter").oninput = e => { const q = e.target.value.toLowerCase(); el.querySelectorAll("[data-cf]").forEach(d => d.style.display = d.dataset.cf.toLowerCase().includes(q) ? "" : "none"); };
    bindLinks(el);
    if (line) { const t = $("#L" + line); if (t) t.scrollIntoView({ block: "center" }); }
  }
  window.proanalyCode = (file, line) => { if (!rendered.code) rendered.code = true; show("code"); renderCode(file, line); };
  document.addEventListener("click", e => { const t = e.target.closest && e.target.closest("[data-code]"); if (t && !t.closest("#page-architecture, #page-quality, #page-impact, #page-code")) window.proanalyCode(t.dataset.code, +t.dataset.codeLine || 1); });

  const RENDER = { overview: renderOverview, findings: renderFindings, memory: renderMemory, relations: renderRelations, symbols: renderSymbols, system: renderSystem, architecture: renderArchitecture, quality: renderQuality, impact: renderImpact, timeline: renderTimeline, code: () => renderCode(), compliance: renderCompliance, recommendations: renderRecs };
  init();
})();
