// Load-test the extension without VS Code: a small stand-in for the 'vscode' module records what the
// extension does. Usage: node test/run.js <proanaly.sarif> <project root>
"use strict";
const Module = require("module");
const path = require("path");
const state = { diags: new Map(), commands: {}, providers: [] };
class Range { constructor(a, b, c, d) { this.start = { line: a, character: b }; this.end = { line: c, character: d }; }
  intersection(o) { return (o.start.line <= this.end.line && o.end.line >= this.start.line) ? this : undefined; } }
class Diagnostic { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } }
class WorkspaceEdit { constructor() { this.edits = []; } replace(uri, range, text) { this.edits.push({ uri, range, text }); } }
class CodeAction { constructor(title, kind) { this.title = title; this.kind = kind; } }
const Uri = { file: p => ({ fsPath: p, toString: () => "file://" + p }), parse: u => { const p = decodeURIComponent(u.replace(/^file:\/\//, "")); return { fsPath: p.replace(/\/$/, ""), toString: () => "file://" + p }; } };
const vscode = {
  Range, Diagnostic, WorkspaceEdit, CodeAction, Uri,
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  CodeActionKind: { QuickFix: "quickfix" }, StatusBarAlignment: { Left: 1 },
  languages: {
    createDiagnosticCollection: () => ({ set: (u, l) => state.diags.set(u.toString(), l), clear: () => state.diags.clear(), dispose() {} }),
    registerCodeActionsProvider: (sel, p) => { state.providers.push(p); return { dispose() {} }; },
  },
  window: { createOutputChannel: () => ({ appendLine() {}, append() {}, dispose() {} }),
    createStatusBarItem: () => ({ show() {}, dispose() {} }), showWarningMessage() {}, showErrorMessage() {}, showInformationMessage() {} },
  workspace: { getConfiguration: () => ({ get: k => ({ minSeverity: "Info" })[k] }), onDidSaveTextDocument: () => ({ dispose() {} }), workspaceFolders: [] },
  commands: { registerCommand: (n, f) => { state.commands[n] = f; return { dispose() {} }; } },
  env: { openExternal() {} },
};
const orig = Module._load;
Module._load = function (req, ...rest) { return req === "vscode" ? vscode : orig.call(this, req, ...rest); };
const ext = require(path.join(__dirname, "..", "extension.js"));
const ctx = { subscriptions: [] };
ext.activate(ctx);
const res = ext.load(process.argv[2], process.argv[3]);
let n = 0; state.diags.forEach(l => n += l.length);
console.log("commands:", Object.keys(state.commands).join(", "));
console.log("diagnostics:", n, "in", state.diags.size, "files; findings counted:", res.count);
let actions = 0;
for (const [uri, fixes] of ext._fixes) {
  for (const f of fixes) {
    const doc = { uri: { toString: () => uri } };
    const acts = state.providers[0].provideCodeActions(doc, f.range);
    actions += acts.length;
    if (acts.length) console.log("quick fix:", acts[0].title.slice(0, 90), "->", JSON.stringify(acts[0].edit.edits[0].text).slice(0, 80));
  }
}
if (!n) { console.error("FAIL: no diagnostics"); process.exit(1); }
console.log("quick fixes:", actions);
console.log("OK");
