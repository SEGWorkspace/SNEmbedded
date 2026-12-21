# ProAnaly for VS Code

Runs ProAnaly on the workspace and shows its findings inline.

* **ProAnaly: Analyze workspace** (or click "ProAnaly" in the status bar) runs `python -m proanaly analyze`, reads the
  SARIF output and shows every finding as a diagnostic (Critical/High as errors, Medium as warnings, Low as info).
* Findings with a fix preview offer a **quick fix** (light bulb) that applies the suggested line.
* **ProAnaly: Open HTML report** opens the full report of the last run.

Install: copy this folder to `~/.vscode/extensions/proanaly` and restart VS Code, or run `npx @vscode/vsce package`
here and install the `.vsix`. Settings: `proanaly.python` (interpreter with ProAnaly's requirements),
`proanaly.toolPath` (the ProAnaly folder, if it is not installed as a package), `proanaly.profile`,
`proanaly.extraArgs`, `proanaly.runOnSave`, `proanaly.minSeverity`.

Test without VS Code: `node test/run.js path/to/proanaly.sarif path/to/project`.
