"""Optional AI review of findings with Claude (Anthropic API).

Off by default. When the user turns it on, ProAnaly sends each selected finding with the surrounding
source lines (never the whole project) to the Anthropic API and records Claude's verdict, explanation and
suggested fix on the finding. Needs `pip install anthropic` and credentials (`ant auth login` or the
ANTHROPIC_API_KEY environment variable)."""
from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from .model import SEVERITY_RANK, ProjectModel

DEFAULT_MODEL = "claude-opus-5-5"
CONTEXT_LINES = 15

SYSTEM = (
    "You are a senior automotive embedded C reviewer (ISO 26262, MISRA C:2012, AUTOSAR). A static analyzer "
    "reported the findings below. For each one, look at the code excerpt and decide whether it is a real "
    "defect (true_positive), not a defect in this code (false_positive), or cannot be decided from the "
    "excerpt (uncertain). Explain in at most three sentences, in plain words a developer can act on, and "
    "give a concrete fix as C code when the finding is real. Judge only from the code shown; say "
    "'uncertain' rather than guess about code you cannot see."
)


def available() -> tuple[bool, str]:
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False, "The 'anthropic' package is not installed (pip install anthropic)."
    return True, ""


def _excerpt(root: Path, file: str, line: int) -> str:
    try:
        lines = (root / file).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    lo, hi = max(1, line - CONTEXT_LINES), min(len(lines), line + CONTEXT_LINES)
    return "\n".join(f"{'>>' if i == line else '  '}{i:5d}  {lines[i - 1]}" for i in range(lo, hi + 1))


def select(model: ProjectModel, limit: int, min_severity: str = "Medium"):
    rank = SEVERITY_RANK.get(min_severity, 2)
    fs = [f for f in model.findings if not f.suppressed and SEVERITY_RANK.get(f.severity, 9) <= rank and f.file]
    return fs[:limit]


def review(model: ProjectModel, limit: int = 20, min_severity: str = "Medium", model_id: str = DEFAULT_MODEL,
           progress=None, client=None) -> dict:
    """Review up to `limit` findings (most severe first). Returns a summary and fills Finding.ai."""
    ok, why = available()
    if not ok and client is None:
        raise RuntimeError(why)
    import anthropic
    from pydantic import BaseModel

    class Verdict(BaseModel):
        index: int
        verdict: Literal["true_positive", "false_positive", "uncertain"]
        explanation: str
        fix: str

    class Review(BaseModel):
        verdicts: list[Verdict]

    client = client or anthropic.Anthropic()
    root = Path(model.root)
    chosen = select(model, limit, min_severity)
    batch = 5
    done = 0
    stats = {"true_positive": 0, "false_positive": 0, "uncertain": 0, "errors": []}
    for start in range(0, len(chosen), batch):
        part = chosen[start:start + batch]
        blocks = []
        for i, f in enumerate(part):
            blocks.append(f"### Finding {i}\nRule: {f.rule} {f.title} ({f.severity})\nLocation: {f.file}:{f.line}"
                          f" in {f.function or 'file scope'}\nAnalyzer message: {f.message}\n"
                          f"Analyzer fix: {f.fix}\n```c\n{_excerpt(root, f.file, f.line)}\n```")
        prompt = ("Review these findings. Return one verdict per finding, using the finding number as "
                  "'index'.\n\n" + "\n\n".join(blocks))
        try:
            resp = client.messages.parse(
                model=model_id,
                max_tokens=16000,
                system=SYSTEM,
                output_config={"effort": "medium"},
                messages=[{"role": "user", "content": prompt}],
                output_format=Review,
            )
        except anthropic.AuthenticationError:
            raise RuntimeError("Anthropic credentials missing or invalid: run 'ant auth login' or set "
                               "ANTHROPIC_API_KEY.")
        except anthropic.APIStatusError as exc:
            stats["errors"].append(f"API error {exc.status_code}: {exc.message}")
            continue
        except anthropic.APIConnectionError as exc:
            stats["errors"].append(f"Network error: {exc}")
            break
        if resp.stop_reason == "refusal" or resp.parsed_output is None:
            stats["errors"].append(f"No review for findings {start}..{start + len(part) - 1} "
                                   f"(stop reason {resp.stop_reason}).")
            continue
        for v in resp.parsed_output.verdicts:
            if 0 <= v.index < len(part):
                part[v.index].ai = {"verdict": v.verdict, "explanation": v.explanation, "fix": v.fix,
                                    "model": model_id}
                stats[v.verdict] += 1
        done += len(part)
        if progress:
            progress(done, len(chosen), "AI review")
    summary = {"model": model_id, "reviewed": done, "selected": len(chosen), **stats}
    model.meta["ai_review"] = summary
    return summary
