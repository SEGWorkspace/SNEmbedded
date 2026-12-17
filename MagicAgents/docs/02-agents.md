# 2. Agents and handoffs

Four specialist agents run in order under one orchestrator. Each has a narrow job, a short
list of tools, and a typed output. The output of each agent is stored and becomes part of
the evidence pack the developer receives.

## 2.1 Orchestrator (not an LLM agent)

A deterministic state machine. It:

- authenticates the user and resolves their project, variant and permissions;
- classifies the task (question, implement, review, impact analysis, test design) to pick a pipeline template;
- runs the agents, enforces loop limits (max 2 Validator→Locator, max 2 Safety→Responder), timeouts and token budgets;
- streams partial results to the user;
- writes every step to the audit log.

### Task types and pipeline templates

| Task type | Example | Pipeline |
|---|---|---|
| **Ask** | "Which SWC sends `VehSpd` to the cluster and at what cycle time?" | Locator → Validator → Responder |
| **Impact analysis** | "What breaks if CB-48213 changes the threshold to 120 km/h?" | Locator (wide) → Validator → Responder → Safety |
| **Implement** | "Implement CB-48213 on branch `feature/xyz`" | Full: Locator → Validator → Responder → Safety → human approve |
| **Review** | "Review MR !412 against its requirements" | Locator (from diff) → Validator → Safety → Responder (review notes) |
| **Test design** | "Write test cases for CB-48213" | Locator → Validator → Responder → Safety |
| **Trace audit** | "Find all ASIL-B requirements in release R3 without a passing test" | Locator (graph query) → Validator → Responder (report) |

## 2.2 Locator agent

**Goal:** find every artifact that matters for the task, ranked, with a reason for each.

| | |
|---|---|
| Input | `LocateRequest { req_ids[], task_text, scope{project, repo, branch, variant, release}, user }` |
| Tools | `trace.walk(id, depth, link_types)`, `search.hybrid(query, filters)`, `code.symbols(name)`, `code.callers(symbol)`, `arxml.find(signal/port)`, `ea.elements(stereotype, name)`, `sp.search(query)`, `<source>.get(id, version)` |
| Method | 1) Graph walk from the requirement ID (parents, children, verifies, implements, CRs, defects). 2) Extract key terms (signal names, SWC names, DIDs, thresholds) from the requirement text. 3) Hybrid search with those terms in each source in parallel. 4) Code expansion: callers/callees, ARXML ports for signals. 5) Rank by graph distance + search score + recency. |
| Output | `ArtifactBundle { items[{source, id, version, uri, kind, snippet, reason, score}], query_log }` |
| Done when | Top items are stable across two search rounds, or the budget is reached |

## 2.3 Validator agent

**Goal:** make sure what was found is correct, current and consistently linked before anyone relies on it.

| | |
|---|---|
| Input | `ArtifactBundle` |
| Checks (deterministic first) | Requirement status (approved, not obsolete); baseline matches the target release; link targets exist and are not suspect; ASIL/CAL of linked items is consistent (child not lower than parent without decomposition); each requirement has a verifying test; code file at the cited commit actually contains the cited symbol; ARXML/DBC signal properties match the requirement (range, unit, cycle time) |
| Checks (LLM) | Does the code or design really satisfy the text? Are there contradictions between requirement, EA model and code? Is something referenced in the text missing from the bundle? |
| Output | `ValidatedBundle { items[ + verdict{ok, stale, conflict, unverified} ], findings[{severity, type, evidence[], suggestion}], coverage{reqs, tests, design, code} }` or `NeedMore { missing[] }` |

## 2.4 Responder agent

**Goal:** produce what the developer asked for, grounded only in the validated bundle.

| | |
|---|---|
| Input | Task + `ValidatedBundle` + project rules (coding standard, MISRA profile, naming, templates) |
| Tools | `code.read`, `code.patch` (sandbox only), `build.check` (compile / static analysis in a sandbox), `test.generate`, `template.fill` |
| Output | `Draft { kind: answer | patch | tests | review | report, body, claims[{text, citations[]}], patch?, proposed_trace_links[], open_questions[] }` |
| Rules | Every claim needs at least one citation from the bundle. No citation, the claim is dropped or moved to `open_questions`. Patches go to a sandbox branch, never to a shared branch. |

## 2.5 Safety agent

**Goal:** catch safety, process and security problems before a human reviewer has to.

| | |
|---|---|
| Input | `Draft` + `ValidatedBundle` + ASIL / CAL of affected items + project safety rules |
| Rule checks (deterministic) | MISRA C:2012 / C++ 2023 via the static analyser in the sandbox; forbidden constructs per ASIL (dynamic memory, recursion, unbounded loops); freedom-from-interference hints (calls across ASIL partitions); every changed function traced to a requirement; every new requirement-to-code link has a test; no secrets or keys in the diff |
| LLM review | Does the change alter a safety mechanism, a diagnostic, a fault reaction or a timing constraint? Does it touch an item in the HARA/TARA? Is a safety-analysis update (FMEA/FTA/DFA) or TARA update needed? ASPICE work products touched (SWE.1–SWE.6, SUP.8–10) and what evidence must be updated |
| Output | `SafetyReport { verdict: pass | pass_with_notes | escalate | block, findings[{standard, clause, severity, evidence, fix}], required_reviews[] }` |
| Limits | The Safety agent **does not approve** safety work products. `escalate` routes to the named safety manager or cybersecurity manager. |

## 2.6 Handoff contract

All handoffs share an envelope so any step can be replayed or audited:

```json
{
  "task_id": "t-2026-12-17-0042",
  "step": "validator",
  "attempt": 1,
  "user": "jdoe",
  "scope": {"project": "BCM-Gen5", "release": "R3.1", "variant": "EU-LHD"},
  "inputs_ref": "s3://magicagents/tasks/t-...-0042/locator/1.json",
  "output": { "...typed payload as above..." },
  "model": {"id": "<model id>", "data_class": "confidential"},
  "tokens": {"in": 41250, "out": 3120},
  "duration_ms": 14800,
  "sources_read": [
    {"system": "codebeamer", "id": "CB-48213", "version": "17"},
    {"system": "git", "repo": "bcm/app", "path": "src/lighting/hazard.c", "commit": "9f1c2ab"}
  ]
}
```

## 2.7 Supporting agents (later phases)

| Agent | Job |
|---|---|
| **Ingestion curator** | Watches connector errors and schema drift, proposes mapping fixes |
| **Trace gardener** | Nightly: finds suspect links, orphans, missing tests; opens a weekly report |
| **Change-impact scout** | On every merge request: lists requirements and tests affected by the diff |
| **Release notes writer** | Builds release notes and the ASPICE evidence list from the graph for a baseline |
| **Feedback learner** | Turns accepted / rejected answers into ranking signals and better prompts (no model training on raw data without approval) |

## 2.8 Quality gates between agents

```mermaid
flowchart LR
    L[Locator] -->|>= 1 requirement found<br/>and >= 1 implementation or design hit| V[Validator]
    L -->|nothing found| H1[[Ask user to narrow scope]]
    V -->|no blocking conflict| R[Responder]
    V -->|requirement obsolete / unapproved| H2[[Stop and tell user]]
    R -->|all claims cited,<br/>patch builds| S[Safety]
    R -->|build fails twice| H3[[Return draft with build log]]
    S -->|pass / notes| U([User])
    S -->|escalate| SM[[Safety / Cybersecurity manager]]
```
