# 7. Risks and mitigations

| # | Risk | Impact | Likelihood | Mitigation |
|---|---|---|---|---|
| R1 | **Wrong or invented answer** (hallucination) presented confidently | High | Medium | Mandatory citations; Validator checks claims against sources; claims without evidence are dropped; "AI-generated draft" label; human gate H2 |
| R2 | **Safety-relevant defect** introduced by an accepted AI patch | Very high | Low–Medium | Sandbox build + static analysis + Safety agent + normal code review and CI; no autonomous merge; ASIL C/D code drafts require a second reviewer |
| R3 | **Tool qualification** (ISO 26262-8 §11): the agents count as a software tool; if outputs are used without full verification, a higher tool confidence level and qualification effort apply | High | High if ignored | Design for TCL1: every output verified by a human or by qualified tools downstream; document tool use cases, error detection and the assessment with the safety team in Phase 2 |
| R4 | **Data leakage** across customer programs or to an external model | Very high | Low | Per-OEM index partitions, ACL filtering before retrieval, model routing by data class, on-prem option, TISAX controls, audit |
| R5 | **Access is not granted** or is very limited by tool owners | High | Medium | Start with one project; read-only service accounts; show audit and rate limits to tool owners; quick wins to earn trust |
| R6 | **Poor traceability data** (missing or wrong links in codebeamer) limits what agents find | Medium | High | Hybrid search does not depend only on links; Trace gardener proposes fixes; trace coverage becomes a visible KPI |
| R7 | **Stale index** gives answers about an old version | Medium | Medium | Live re-read of top hits; version and age shown on every citation; webhooks and delta queries |
| R8 | **Load on production ALM servers** | Medium | Medium | Rate limits, off-hours bulk import, replicas, incremental sync |
| R9 | **Prompt injection** through documents or code comments | High | Medium | Source content treated as data; no write tools for reading agents; tool allow-lists; red-team tests in Phase 1 |
| R10 | **Engineer trust and adoption**: too slow, too wrong, or seen as surveillance | High | Medium | Speed budget; streaming results; benchmarks shared openly; no individual productivity tracking; works-council involvement |
| R11 | **Vendor API changes** (codebeamer, PTC, EA versions differ per site) | Medium | Medium | One connector per source with contract tests; version detection; fallback to export-based import |
| R12 | **Cost growth** from large contexts and many calls | Medium | Medium | Pre-built indexes, deterministic checks before LLM calls, caching per task, budget per task in the orchestrator, smaller models for ranking |
| R13 | **IP and licensing**: generated code resembling third-party code | Medium | Low | Model/provider terms reviewed by legal; code-similarity scan in CI for AI-assisted MRs |
| R14 | **Over-reliance**: engineers stop reading the requirement themselves | Medium | Medium | Always show the source requirement text next to the draft; training; Safety agent is described as a pre-screen, not an approver |

## Open questions for the organisation

1. Which Git servers, codebeamer, EA and PTC versions and hosting (on-prem or cloud) are in use?
2. Is there an approved LLM provider and region today, or must Phase 0 run on-prem?
3. Which OEM contracts restrict AI processing of their specifications?
4. Which pilot project and team? Which ASIL range does it cover?
5. Who in the safety organisation owns the tool confidence assessment?
6. Is SharePoint Online (Microsoft 365) or SharePoint Server used?
