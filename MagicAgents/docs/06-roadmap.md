# 6. Roadmap and quick wins

Start read-only with the questions engineers ask every day, prove the time saved, then
add writing and safety features. Durations assume a core team of 4–6 people (2 backend,
1 data/search, 1 ML/prompt, 1 domain/safety engineer part-time, 1 product owner) and
tool-admin support for access.

## 6.1 Phases

```mermaid
gantt
    title MagicAgents phased plan (indicative)
    dateFormat  YYYY-MM-DD
    axisFormat  %b %Y
    section Phase 0 Foundations
    Access approvals, security review   :p0a, 2027-01-11, 4w
    Git + codebeamer connectors, index  :p0b, 2027-01-25, 6w
    Pilot "Ask" with 1 team             :p0c, after p0b, 2w
    section Phase 1 Trace + Ask
    EA + SharePoint connectors           :p1a, after p0c, 6w
    Traceability graph v1               :p1b, after p0c, 6w
    Impact analysis + trace audit        :p1c, after p1b, 4w
    section Phase 2 Draft + Safety
    Responder drafts (tests, patches)   :p2a, after p1c, 6w
    Safety agent rule pack v1           :p2b, after p1c, 6w
    Tool confidence assessment          :p2c, after p1c, 8w
    section Phase 3 Write-back + scale
    MR creation, link proposals         :p3a, after p2a, 6w
    PTC + other connectors              :p3b, after p2a, 8w
    Rollout to more programs            :p3c, after p3a, 8w
```

### Phase 0: Foundations (about 8–10 weeks)

- Get read-only service accounts for one Git server and codebeamer for **one pilot project**.
- Security review, data classification, model endpoint decision (doc 04).
- Build the Git and codebeamer connectors, the hybrid index, and the orchestrator with Locator + Responder only.
- Entry point: a simple web chat or VS Code panel.
- **Exit criteria:** 20 pilot engineers use it weekly; on a 50-question benchmark, the right file or item is in the top 5 for ≥ 80 % of questions.

### Phase 1: Traceability and impact (about 10–12 weeks)

- EA and SharePoint connectors; ARXML/DBC parsers; alias/concept table.
- Traceability graph v1 with explicit links and ID mentions.
- Validator agent.
- Task types: Ask, Impact analysis, Trace audit.
- **Exit criteria:** Impact analysis for a requirement change in < 5 minutes, reviewed as "complete" by a senior engineer in ≥ 70 % of samples.

### Phase 2: Drafting and safety pre-screen (about 12 weeks)

- Responder writes test cases, unit tests, code patches in a sandbox with build + static analysis.
- Safety agent rule pack v1: MISRA, ASIL rules, trace completeness, ASPICE work-product checklist, 21434 triggers.
- **Tool confidence level** determination per ISO 26262-8 §11 with the safety team; aim for TCL1 by keeping full human review of outputs.
- **Exit criteria:** ≥ 50 % of AI-drafted unit tests accepted with small edits; zero safety-relevant defects introduced by accepted drafts in the pilot.

### Phase 3: Write-back and scale (ongoing)

- Create branches and merge requests as the user; propose trace links in codebeamer for owner confirmation.
- PTC Windchill / RV&S, Jira, Polarion, CI result connectors.
- Supporting agents: Trace gardener, Change-impact scout on every MR, Release notes / ASPICE evidence writer.
- Roll out by program, with per-OEM partitions.

## 6.2 Quick wins (first 3 months)

These need only the Git and codebeamer connectors and a read-only index, and they hit the
most common time sinks.

| # | Quick win | Who saves time | Typical today | Target |
|---|---|---|---|---|
| 1 | **"Where is CB-xxxx implemented?"** Requirement → files, functions, tests, MRs | Developers, testers | 30–60 min | < 2 min |
| 2 | **Requirement digest**: requirement + parents + children + linked tests + open defects on one page | Developers, new joiners | 20–40 min | < 1 min |
| 3 | **Signal lookup**: "Who sends/receives `VehSpd`, cycle time, range, unit?" across DBC/ARXML/code | Integrators, HMI and diag devs | 15–30 min | < 1 min |
| 4 | **MR requirement check**: on each merge request, list the requirements referenced and flag missing ones | Reviewers | 10–20 min per MR | automatic |
| 5 | **Test gap list**: requirements in a release without linked tests or with failing last runs | Test leads, project leads | hours per release | minutes |
| 6 | **Onboarding Q&A** on a project's specs and code | New joiners | days of ramp-up | fewer interruptions of seniors |

## 6.3 KPIs

| KPI | How measured |
|---|---|
| Time to first useful answer | Task timestamps |
| Engineer hours saved per week | Before/after time studies on the six quick-win tasks, plus self-reported estimate on accept |
| Retrieval quality | Top-5 hit rate on a maintained benchmark per project |
| Draft acceptance rate | Accept / edit / reject on H2 |
| Trace coverage improvement | % of requirements with design + code + test links, per release |
| Safety escapes | Defects traced back to accepted AI drafts (target: zero) |
| Adoption | Weekly active engineers per program |

## 6.4 Team and prerequisites

- Sponsorship from engineering management and the safety/quality organisation.
- Named tool admins for Git, codebeamer, EA, SharePoint, PTC.
- Information-security approval of the deployment option and model endpoint.
- Works-council agreement where telemetry includes engineer activity.
- A pilot team that is willing to give weekly feedback.

## 6.5 First concrete steps

1. Pick the pilot project and the five most frequent "search" questions engineers ask on it.
2. Request read-only access to its Git group and codebeamer project.
3. Build a 50-question benchmark with correct answers from the pilot team.
4. Build the Git + codebeamer connectors and the index; measure top-5 hit rate.
5. Ship quick wins 1–3 to the pilot team; measure time saved after four weeks.
