"""Rule engine: runs every enabled rule over the project model and collects findings."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from ..config import Profile
from ..model import SEVERITY_RANK, Finding, Function, Loop, ProjectModel


@dataclass
class RuleInfo:
    id: str
    title: str
    group: str
    severity: str
    refs: dict[str, str]
    func: Callable = None
    description: str = ""


RULES: dict[str, RuleInfo] = {}

GROUPS = {"MEM": "Memory safety", "PTR": "Pointers and heap", "LOOP": "Loops and counters",
          "INT": "Integer arithmetic", "SHR": "Shared data, interrupts and tasks", "TIM": "Timing",
          "STR": "Structure and resources", "ARX": "AUTOSAR interfaces", "MSR": "MISRA C:2012 guidelines",
          "SEC": "Cybersecurity (untrusted input)", "FFI": "ASIL and freedom from interference",
          "HIS": "HIS metrics", "DUP": "Duplicate code", "CAN": "CAN signals (DBC)", "SVD": "Peripheral registers (SVD)",
          "ERR": "Error handling", "TRC": "Requirements traceability",
          "RNG": "Value range proofs"}


def rule(rule_id: str, title: str, severity: str, refs: dict[str, str], description: str = ""):
    def deco(fn):
        RULES[rule_id] = RuleInfo(id=rule_id, title=title, group=rule_id.split("-")[0], severity=severity,
                                  refs=refs, func=fn, description=description)
        return fn
    return deco


class Context:
    """Shared helpers for rules."""

    def __init__(self, model: ProjectModel, profile: Profile):
        self.model = model
        self.profile = profile
        self._lines: dict[str, list[str]] = {}
        self._isr_reach: Optional[set[str]] = None

    # source text ---------------------------------------------------------------------------------------------
    def raw_line(self, file: str, line: int):
        """The source line exactly as written (with indentation), or None."""
        self.line_text(file, line)
        lines = self._lines.get(file, [])
        return lines[line - 1] if 0 < line <= len(lines) else None

    def line_text(self, file: str, line: int) -> str:
        if file not in self._lines:
            try:
                self._lines[file] = (Path(self.model.root) / file).read_text(
                    encoding="utf-8", errors="replace").splitlines()
            except OSError:
                self._lines[file] = []
        lines = self._lines[file]
        return lines[line - 1].strip() if 0 < line <= len(lines) else ""

    # functions ---------------------------------------------------------------------------------------------
    def fn(self, fid: Optional[str]) -> Optional[Function]:
        return self.model.functions.get(fid) if fid else None

    def isr_context(self) -> set[str]:
        """Functions that run in interrupt context: ISRs and everything they call."""
        if self._isr_reach is None:
            graph: dict[str, set[str]] = {}
            for c in self.model.calls:
                graph.setdefault(c.caller, set()).add(c.callee)
            reach: set[str] = set()
            todo = [f.id for f in self.model.functions.values() if f.is_isr]
            while todo:
                f = todo.pop()
                if f in reach:
                    continue
                reach.add(f)
                todo.extend(graph.get(f, ()))
            self._isr_reach = reach
        return self._isr_reach

    def loop(self, lid: str) -> Optional[Loop]:
        return self.model.loops.get(lid)

    # finding factory ---------------------------------------------------------------------------------------
    def finding(self, rule_id: str, file: str, line: int, message: str, fix: str, *, function: str = "",
                symbol: str = "", severity: Optional[str] = None, confidence: str = "High") -> Finding:
        info = RULES[rule_id]
        return Finding(rule=rule_id, severity=severity or info.severity, confidence=confidence,
                       title=info.title, message=message, fix=fix, file=file, line=line,
                       function=self.model.fname(function) if function else "", symbol=symbol,
                       refs=dict(info.refs), snippet=self.line_text(file, line))


def analyze(model: ProjectModel, profile: Optional[Profile] = None, progress=None,
            suppressions: Optional[dict[str, str]] = None) -> list[Finding]:
    """Run all enabled rules. Suppressions map a finding key to the reviewer's reason."""
    from . import rules  # noqa: F401  (registers the rules)
    from ..recommend import build_recommendations

    profile = profile or Profile.from_dict(model.profile)
    for k in [k for k in model.meta if k.startswith("_")]:
        del model.meta[k]
    ctx = Context(model, profile)
    findings: list[Finding] = []
    enabled = [r for r in RULES.values() if profile.rule_enabled(r.id)]
    phases = ["Metrics", "Untrusted input", "Value ranges", "Schedule", "Fix previews", "Compliance"]
    total = len(enabled) + len(phases)

    def step(i: int, what: str) -> None:
        if progress:
            progress(i, total, what)

    def guarded(what: str, fn: Callable, default=None):
        """Run one phase; a failure is reported as a finding and must not lose the other results."""
        try:
            return fn()
        except Exception as exc:
            findings.append(Finding(rule="TOOL", severity="Info", confidence="Low", title=f"{what} could not run",
                                    message=f"The '{what}' step failed, so its results are missing: {exc!r}",
                                    fix="Report this to the tool owner.", file="", line=0))
            return default

    for i, r in enumerate(sorted(enabled, key=lambda r: r.id)):
        step(i, r.id)
        try:
            out: Iterable[Finding] = r.func(ctx) or []
            findings.extend(out)
        except Exception as exc:          # one broken rule must not stop the analysis
            findings.append(Finding(rule=r.id, severity="Info", confidence="Low", title=r.title,
                                    message=f"Rule could not run: {exc!r}", fix="Report this to the tool owner.",
                                    file="", line=0))
    from ..metrics import ensure as ensure_metrics
    from ..taint import ensure as ensure_taint
    n = len(enabled)
    step(n, phases[0])
    guarded(phases[0], lambda: ensure_metrics(model, profile))
    step(n + 1, phases[1])
    guarded(phases[1], lambda: ensure_taint(model, profile))
    from ..ranges import ensure as ensure_ranges
    step(n + 2, phases[2])
    proofs = guarded(phases[2], lambda: ensure_ranges(model)["verdicts"], [])
    step(n + 3, phases[3])
    if "_schedule" not in model.meta:
        from ..schedule import compute as compute_schedule
        model.meta["_schedule"] = guarded(phases[3], lambda: compute_schedule(model, profile), {})
    from .fixes import attach
    step(n + 4, phases[4])
    attach(ctx, findings)
    # files that did not parse cleanly give less certain results
    for f in findings:
        fi = model.files.get(f.file)
        if fi is not None and fi.errors:
            f.confidence = {"High": "Medium", "Medium": "Low"}.get(f.confidence, f.confidence)
            f.message += f" (Note: {f.file} has {fi.errors} parse error(s), so this result is less certain.)"
    # de-duplicate (same rule, same place, same symbol)
    uniq: dict[str, Finding] = {}
    for f in findings:
        uniq.setdefault(f.key + "|" + f.message, f)
    findings = sorted(uniq.values(), key=lambda f: (SEVERITY_RANK.get(f.severity, 9), f.file, f.line, f.rule))
    # a value range proof settles "maybe" index findings at the same access
    safe = {(x["file"], x["line"], x["array"]): x for x in proofs if x["verdict"] == "safe"}
    for f in findings:
        if f.rule in ("MEM-10", "SEC-01", "MEM-02") and not f.suppressed:
            hit = next((x for (fl, ln, arr), x in safe.items() if fl == f.file and ln == f.line), None)
            if hit is not None:
                f.suppressed = True
                f.suppress_reason = (f"Value range analysis proves '{hit['index']}' stays in "
                                     f"{hit['range'][0]}..{hit['range'][1]} for a {hit['length']}-element array.")
    suppressions = suppressions or {}
    for f in findings:
        if f.key in suppressions:
            f.suppressed = True
            f.suppress_reason = suppressions[f.key]
    model.findings = findings
    model.recommendations = build_recommendations(model, profile)
    step(n + 5, phases[5])
    from ..compliance import build as build_compliance
    model.meta["compliance"] = build_compliance(model)
    model.analyzed = True
    step(total, "done")
    return findings
