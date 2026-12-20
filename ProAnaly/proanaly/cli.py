"""Command line: `proanaly analyze <path>` for CI, `proanaly gui` for the desktop app."""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import __version__
from .config import Profile, builtin_profiles
from .model import SEVERITIES, SEVERITY_RANK


def _progress(done: int, total: int, what: str) -> None:
    if sys.stderr.isatty():
        sys.stderr.write(f"\r  parsing {done}/{total} {what[:60]:<60}")
        if done == total:
            sys.stderr.write("\n")


def cmd_analyze(a: argparse.Namespace) -> int:
    from . import suppress
    from .analysis.engine import analyze
    from .loader import clone_repo
    from .memory import compute_memory, read_stack_usage
    from .project import load_project
    from .report.export import save_csv, save_sarif
    from .report.html import save_html

    root = a.path
    if a.git:
        token = os.environ.get(a.token_env) if a.token_env else None
        print(f"Cloning {a.git} ...")
        root = str(clone_repo(a.git, token=token, branch=a.branch))
    profile = Profile.load(a.profile)
    if a.define:
        profile.defines += a.define
    if a.include:
        profile.include_paths += [str(Path(p).resolve()) for p in a.include]
    if a.stack_budget is not None:
        profile.stack_budget = a.stack_budget
    t0 = time.time()
    model = load_project(root, profile, progress=_progress, workers=a.jobs)
    if a.su:
        compute_memory(model, profile, read_stack_usage(a.su))
        from .project import post_load
        post_load(model, profile)
    if a.asil or a.ld or a.dbc or a.svd or a.requirements:
        from .project import apply_inputs
        apply_inputs(model, profile, a.asil, a.ld, a.dbc, a.svd, a.requirements)
    if a.elf or a.map:
        from .binfile import apply_build_output
        ex = apply_build_output(model, a.elf, a.map)
        sec = ex.get("sections") or {}
        print(f"Linker: .text {sec.get('text', 0)} B, .data {sec.get('data', 0)} B, .bss {sec.get('bss', 0)} B, "
              f".rodata {sec.get('rodata', 0)} B")
    findings = analyze(model, profile, suppressions=suppress.load(root))
    from . import baseline as bl
    if a.baseline:
        if Path(a.baseline).exists():
            res = bl.compare(model, bl.load(a.baseline))
            print(f"Baseline: {res['new']} new, {len(res['fixed'])} fixed, {res['existing']} unchanged")
        else:
            print(f"Baseline {a.baseline} not found: every finding counts as new.")
            res = bl.compare(model, {"findings": [], "memory": {}})
    if a.impact_base:
        from . import impact
        try:
            res = impact.run(model, profile, a.impact_base, workers=a.jobs)
            print(f"Change impact vs {res['base']}: {res['summary']}")
        except Exception as exc:
            print(f"Change impact skipped: {exc}")
    if a.ai_review:
        from .ai_review import review
        try:
            r = review(model, limit=a.ai_review, model_id=a.ai_model or profile.ai_model)
            print(f"AI review ({r['model']}): {r['reviewed']} reviewed, {r['true_positive']} confirmed, "
                  f"{r['false_positive']} likely false positives, {r['uncertain']} undecided")
            for e in r["errors"]:
                print(f"  AI review: {e}")
        except RuntimeError as exc:
            print(f"AI review skipped: {exc}")
    if a.history:
        hist = bl.append_history(model, a.history, label=a.label or "")
        print(f"History: {len(hist)} runs in {a.history}")
    s = model.summary()
    print(f"ProAnaly {__version__}: {s['files']} files, {s['functions']} functions, {s['variables']} variables, "
          f"{s['macros']} macros in {time.time() - t0:.1f}s")
    t = model.memory["totals"]
    print(f"Memory: .data {t['data']} B, .bss {t['bss']} B, .rodata {t['rodata']} B, worst stack {t['worst_stack']} B")
    print("Findings: " + ", ".join(f"{k} {v}" for k, v in s["findings"].items() if v) if findings else "Findings: none")
    if a.verbose:
        for f in findings:
            if not f.suppressed:
                print(f"  {f.severity:<8} {f.rule:<8} {f.file}:{f.line}  {f.message}")
    out = Path(a.out) if a.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    html = a.html or (str(out / "proanaly_report.html") if out else None)
    if html:
        print(f"HTML report: {save_html(model, html)}")
    if a.sarif or out:
        print(f"SARIF: {save_sarif(model, a.sarif or out / 'proanaly.sarif')}")
    if a.json or out:
        p = Path(a.json or out / "proanaly_model.json")
        model.save_json(p)
        print(f"JSON model: {p}")
    if a.db or out:
        p = Path(a.db or out / "proanaly_model.sqlite")
        model.save_sqlite(p)
        print(f"SQLite model: {p}")
    if a.csv or out:
        files = save_csv(model, a.csv or out / "csv")
        print(f"CSV: {files[0].parent}")
    if a.markdown or out:
        from .report.markdown import save_markdown
        print(f"Markdown summary: {save_markdown(model, a.markdown or out / 'proanaly_summary.md')}")
    if a.patch or out:
        from .patches import patched_findings, save_patch
        p = save_patch(model, a.patch or out / "proanaly_fixes.patch")
        print(f"Fix previews: {len(patched_findings(model))} in {p} (review, then 'git apply')")
    if a.tests:
        from .testgen import generate
        files = generate(model, a.tests, a.test_framework)
        print(f"Unit test skeletons ({a.test_framework}): {len(files)} files in {a.tests}")
    if a.trace_csv or (out and (model.meta.get("trace") or {}).get("enabled")):
        from .trace import csv_text
        p = Path(a.trace_csv or out / "proanaly_traceability.csv")
        p.write_text(csv_text(model), encoding="utf-8")
        print(f"Traceability matrix: {p}")
    if a.pdf:
        from .report.pdf import save_pdf
        try:
            print(f"PDF report: {save_pdf(model, a.pdf)}")
        except Exception as exc:          # Qt WebEngine missing or no GPU/display support
            print(f"PDF export failed: {exc}")
    if a.save_baseline:
        print(f"Baseline saved: {bl.save(model, a.save_baseline, label=a.label or '')}")
    if a.fail_on_new and a.baseline:
        limit = SEVERITY_RANK[a.fail_on_new.capitalize()]
        new = [f for f in findings if f.status == "new" and SEVERITY_RANK[f.severity] <= limit]
        if new:
            print(f"FAILED: {len(new)} new finding(s) at {a.fail_on_new} or worse.")
            return 2
    if a.fail_on:
        limit = SEVERITY_RANK[a.fail_on.capitalize()]
        bad = [f for f in findings if not f.suppressed and SEVERITY_RANK[f.severity] <= limit]
        if bad:
            print(f"FAILED: {len(bad)} finding(s) at {a.fail_on} or worse.")
            return 2
    return 0


def cmd_profiles(_a) -> int:
    for pid, path in builtin_profiles().items():
        p = Profile.load(path)
        print(f"{pid:<10} {p.name}  (target {p.triple}, stack budget {p.stack_budget} B)")
    return 0


def cmd_gui(a) -> int:
    from .gui.app import run
    return run(a.path if getattr(a, "path", None) else None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="proanaly", description="Static analysis of embedded/automotive C projects.")
    ap.add_argument("--version", action="version", version=f"ProAnaly {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    an = sub.add_parser("analyze", help="parse and analyze a project, write reports")
    an.add_argument("path", nargs="?", default=".", help="project folder")
    an.add_argument("--git", help="clone this Git URL instead of using a folder")
    an.add_argument("--branch", help="branch to clone")
    an.add_argument("--token-env", help="environment variable that holds a Git access token")
    an.add_argument("-p", "--profile", default="cortex-m", help="profile id or JSON file (see 'proanaly profiles')")
    an.add_argument("-D", "--define", action="append", help="extra preprocessor define")
    an.add_argument("-I", "--include", action="append", help="extra include folder")
    an.add_argument("--stack-budget", type=int, help="stack budget in bytes")
    an.add_argument("--su", help="folder with GCC -fstack-usage .su files (exact frame sizes)")
    an.add_argument("-o", "--out", help="write every report into this folder")
    an.add_argument("--html", help="HTML report path")
    an.add_argument("--sarif", help="SARIF 2.1.0 path")
    an.add_argument("--json", help="JSON model path")
    an.add_argument("--db", help="SQLite model path")
    an.add_argument("--csv", help="folder for CSV tables")
    an.add_argument("--fail-on", choices=[s.lower() for s in SEVERITIES], help="exit 2 if findings at this level")
    an.add_argument("--elf", help="linked ELF image: exact symbol and section sizes")
    an.add_argument("--map", help="GNU ld .map file: exact per-file section sizes")
    an.add_argument("--markdown", help="Markdown summary path (for PR comments / CI job summaries)")
    an.add_argument("--patch", help="write fix previews as a unified diff (sources are never changed)")
    an.add_argument("--pdf", help="PDF report path (needs PySide6 with Qt WebEngine)")
    an.add_argument("--save-baseline", help="save this run's findings and memory as a baseline JSON")
    an.add_argument("--baseline", help="compare with a baseline JSON: findings become new / existing")
    an.add_argument("--fail-on-new", choices=[s.lower() for s in SEVERITIES],
                    help="with --baseline: exit 2 only for NEW findings at this level or worse")
    an.add_argument("--history", help="append this run to a history JSON (trend chart in the report)")
    an.add_argument("--label", help="label for the baseline / history entry, e.g. a commit id")
    an.add_argument("--ai-review", type=int, metavar="N",
                    help="ask Claude to review the N most severe findings (sends code excerpts to the "
                         "Anthropic API; needs 'pip install anthropic' and ANTHROPIC_API_KEY or 'ant auth login')")
    an.add_argument("--ai-model", help="Claude model for --ai-review (default from the profile)")
    an.add_argument("--asil", help="ASIL allocation JSON (default: proanaly_asil.json in the project)")
    an.add_argument("--ld", help="GNU linker script with MEMORY regions (default: first *.ld found)")
    an.add_argument("--dbc", action="append", help="CAN database (.dbc); repeat for several (default: all *.dbc)")
    an.add_argument("--svd", action="append", help="CMSIS-SVD register file (default: first *.svd found)")
    an.add_argument("--requirements", help="requirement list CSV/JSON (id,title,asil; default: requirements.csv)")
    an.add_argument("--trace-csv", help="write the requirements traceability matrix as CSV")
    an.add_argument("--impact-base", metavar="REV_OR_DIR",
                    help="change impact against a Git revision (HEAD~1, main) or a folder with the old version")
    an.add_argument("--tests", metavar="DIR", help="write unit test skeletons with boundary values into DIR")
    an.add_argument("--test-framework", choices=["unity", "gtest"], default="unity", help="framework for --tests")
    an.add_argument("-j", "--jobs", type=int, help="parallel parser processes")
    an.add_argument("-v", "--verbose", action="store_true", help="print every finding")
    an.set_defaults(func=cmd_analyze)
    pr = sub.add_parser("profiles", help="list target profiles")
    pr.set_defaults(func=cmd_profiles)
    gu = sub.add_parser("gui", help="start the desktop app")
    gu.add_argument("path", nargs="?", help="project folder to open")
    gu.set_defaults(func=cmd_gui)
    a = ap.parse_args(argv)
    if not a.cmd:
        return cmd_gui(a)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
