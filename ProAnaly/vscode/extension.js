// ProAnaly VS Code extension: runs `proanaly analyze`, reads the SARIF output and shows findings as
// diagnostics with quick fixes taken from SARIF `fixes` (ProAnaly's fix previews).
"use strict";
const vscode = require("vscode");
const cp = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const SEV = ["Critical", "High", "Medium", "Low", "Info"];
let diagnostics, status, output, lastOut = null, running = null;
const fixesByUri = new Map();   // uri string -> [{range, title, edits:[{uri, range, text}]}]

function cfg() { return vscode.workspace.getConfiguration("proanaly"); }

function severityOf(result) {
  const s = (result.properties && result.properties.severity) || "";
  if (s === "Critical" || s === "High") return vscode.DiagnosticSeverity.Error;
  if (s === "Medium") return vscode.DiagnosticSeverity.Warning;
  if (s === "Low") return vscode.DiagnosticSeverity.Information;
  return result.level === "error" ? vscode.DiagnosticSeverity.Error
    : result.level === "warning" ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Hint;
}

function resolveUri(root, loc) {
  const uri = loc.uri || "";
  if (/^file:/.test(uri)) return vscode.Uri.parse(uri);
  return vscode.Uri.file(path.join(root, decodeURIComponent(uri)));
}

/** Turn one SARIF log into {diagnostics: Map<uri, Diagnostic[]>, fixes: Map<uri, fix[]>, count}. */
function parseSarif(sarif, root, minSeverity) {
  const out = new Map(), fixes = new Map();
  const limit = SEV.indexOf(minSeverity || "Low");
  let count = 0;
  for (const run of sarif.runs || []) {
    const base = run.originalUriBaseIds && run.originalUriBaseIds.SRCROOT && run.originalUriBaseIds.SRCROOT.uri;
    const rootDir = base ? vscode.Uri.parse(base).fsPath : root;
    for (const r of run.results || []) {
      if (r.suppressions && r.suppressions.length) continue;
      const sev = (r.properties && r.properties.severity) || "Low";
      if (SEV.indexOf(sev) > limit && limit >= 0) continue;
      const loc = r.locations && r.locations[0] && r.locations[0].physicalLocation;
      if (!loc) continue;
      const uri = resolveUri(rootDir, loc.artifactLocation);
      const line = Math.max(0, ((loc.region && loc.region.startLine) || 1) - 1);
      const range = new vscode.Range(line, 0, line, 1000);
      const d = new vscode.Diagnostic(range, `[${sev}] ${r.message.text}`, severityOf(r));
      d.source = "ProAnaly";
      d.code = r.ruleId;
      const key = uri.toString();
      if (!out.has(key)) out.set(key, { uri, list: [] });
      out.get(key).list.push(d);
      count++;
      for (const fx of r.fixes || []) {
        const edits = [];
        for (const ch of fx.artifactChanges || []) {
          const furi = resolveUri(rootDir, ch.artifactLocation);
          for (const rep of ch.replacements || []) {
            const dr = rep.deletedRegion;
            edits.push({ uri: furi, range: new vscode.Range(dr.startLine - 1, (dr.startColumn || 1) - 1, (dr.endLine || dr.startLine) - 1, (dr.endColumn || 1) - 1), text: (rep.insertedContent && rep.insertedContent.text) || "" });
          }
        }
        if (!fixes.has(key)) fixes.set(key, []);
        fixes.get(key).push({ range, diagnostic: d, title: `ProAnaly fix (${r.ruleId}): ${(fx.description && fx.description.text) || "apply suggested change"}`.slice(0, 160), edits });
      }
    }
  }
  return { diagnostics: out, fixes, count };
}

function workspaceRoot() {
  const ws = vscode.workspace.workspaceFolders;
  if (!ws || !ws.length) return null;
  const sub = cfg().get("projectPath") || "";
  return sub ? path.resolve(ws[0].uri.fsPath, sub) : ws[0].uri.fsPath;
}

function analyze() {
  const root = workspaceRoot();
  if (!root) { vscode.window.showWarningMessage("ProAnaly: open a folder first."); return Promise.resolve(); }
  if (running) return running;
  const outDir = fs.mkdtempSync(path.join(os.tmpdir(), "proanaly-"));
  const sarif = path.join(outDir, "proanaly.sarif"), html = path.join(outDir, "proanaly_report.html");
  const args = ["-m", "proanaly", "analyze", root, "-p", cfg().get("profile") || "cortex-m", "--sarif", sarif, "--html", html]
    .concat(cfg().get("extraArgs") || []);
  const env = Object.assign({}, process.env);
  const tool = cfg().get("toolPath");
  if (tool) env.PYTHONPATH = tool + (env.PYTHONPATH ? path.delimiter + env.PYTHONPATH : "");
  status.text = "$(sync~spin) ProAnaly";
  output.appendLine(`> ${cfg().get("python")} ${args.join(" ")}`);
  running = new Promise(resolve => {
    const p = cp.spawn(cfg().get("python") || "python3", args, { cwd: root, env });
    p.stdout.on("data", b => output.append(b.toString()));
    p.stderr.on("data", b => output.append(b.toString()));
    p.on("error", err => { vscode.window.showErrorMessage(`ProAnaly could not start: ${err.message}`); finish(); });
    p.on("close", code => {
      if (fs.existsSync(sarif)) {
        load(sarif, root);
        lastOut = html;
      } else {
        vscode.window.showErrorMessage(`ProAnaly failed (exit ${code}). See the ProAnaly output channel.`);
      }
      finish();
    });
    function finish() { running = null; if (!fs.existsSync(sarif)) status.text = "ProAnaly"; resolve(); }
  });
  return running;
}

function load(sarifPath, root) {
  const res = parseSarif(JSON.parse(fs.readFileSync(sarifPath, "utf8")), root, cfg().get("minSeverity"));
  diagnostics.clear();
  fixesByUri.clear();
  for (const { uri, list } of res.diagnostics.values()) diagnostics.set(uri, list);
  for (const [k, v] of res.fixes) fixesByUri.set(k, v);
  status.text = `$(shield) ProAnaly ${res.count}`;
  status.tooltip = `${res.count} findings. Click to analyze again.`;
  return res;
}

const codeActions = {
  provideCodeActions(document, range) {
    const list = fixesByUri.get(document.uri.toString()) || [];
    return list.filter(f => f.range.intersection ? f.range.intersection(range) : true).map(f => {
      const a = new vscode.CodeAction(f.title, vscode.CodeActionKind.QuickFix);
      const we = new vscode.WorkspaceEdit();
      f.edits.forEach(e => we.replace(e.uri, e.range, e.text));
      a.edit = we;
      a.diagnostics = [f.diagnostic];
      a.isPreferred = true;
      return a;
    });
  }
};

function activate(context) {
  diagnostics = vscode.languages.createDiagnosticCollection("proanaly");
  output = vscode.window.createOutputChannel("ProAnaly");
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  status.text = "ProAnaly";
  status.command = "proanaly.analyze";
  status.show();
  context.subscriptions.push(diagnostics, output, status,
    vscode.commands.registerCommand("proanaly.analyze", analyze),
    vscode.commands.registerCommand("proanaly.clear", () => { diagnostics.clear(); fixesByUri.clear(); status.text = "ProAnaly"; }),
    vscode.commands.registerCommand("proanaly.openReport", () => {
      if (lastOut && fs.existsSync(lastOut)) vscode.env.openExternal(vscode.Uri.file(lastOut));
      else vscode.window.showInformationMessage("ProAnaly: run 'Analyze workspace' first.");
    }),
    vscode.languages.registerCodeActionsProvider({ language: "c" }, codeActions, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }),
    vscode.workspace.onDidSaveTextDocument(doc => { if (cfg().get("runOnSave") && /\.(c|h)$/i.test(doc.fileName)) analyze(); }));
}

function deactivate() {}

module.exports = { activate, deactivate, parseSarif, load, codeActions, _fixes: fixesByUri };
