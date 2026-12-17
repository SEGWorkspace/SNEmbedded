# 1. Architecture

## 1.1 Layers

```mermaid
flowchart TB
    subgraph UX[Entry points]
        IDE[IDE plugin<br/>VS Code / Eclipse]
        CHAT[Teams / web chat]
        CBUI[codebeamer button<br/>'Analyse this item']
        CI[CI pipeline hook<br/>on merge request]
    end

    subgraph ORCH[Orchestration layer]
        API[Task API + auth<br/>SSO / OIDC]
        OR[Orchestrator<br/>state machine]
        Q[(Task queue)]
        POL[Policy engine<br/>who may see what]
    end

    subgraph AG[Agent layer]
        LOC[Locator]
        VAL[Validator]
        RES[Responder]
        SAF[Safety]
    end

    subgraph KN[Knowledge layer]
        IDX[(Hybrid search index<br/>BM25 + vectors)]
        TG[(Traceability graph)]
        CACHE[(Artifact cache<br/>versioned blobs)]
        MEM[(Project rules<br/>coding std, safety rules)]
    end

    subgraph CON[Connector layer — one MCP server per source]
        CGIT[Git connector]
        CCB[codebeamer connector]
        CPTC[PTC connector]
        CEA[EA connector]
        CSP[SharePoint connector]
        COTH[Others: Jira, Polarion,<br/>DOORS, Artifactory, Jenkins]
    end

    subgraph SRC[Source systems — owned by the org]
        GIT[(GitLab / Bitbucket /<br/>Gerrit)]
        CB[(codebeamer ALM)]
        PTC[(Windchill PLM /<br/>Windchill RV&S)]
        EA[(EA repository DB /<br/>Pro Cloud Server)]
        SP[(SharePoint Online /<br/>Server)]
    end

    LLM[[Model gateway<br/>on-prem or regional cloud]]
    AUD[(Audit log<br/>append-only)]

    UX --> API --> OR
    OR <--> Q
    OR --> LOC & VAL & RES & SAF
    POL -.enforces.-> LOC & VAL & RES & SAF
    LOC & VAL & RES & SAF --> LLM
    LOC & VAL --> IDX & TG
    RES & SAF --> MEM
    LOC & VAL & RES --> CON
    CON --> SRC
    CON --> IDX & TG & CACHE
    OR --> AUD
```

| Layer | Job | Main choices |
|---|---|---|
| Entry points | Where tasks start | IDE plugin first (developers live there), then chat, a codebeamer custom action, and a CI hook |
| Orchestration | Runs the pipeline as a state machine, retries, timeouts, budget | Durable workflow engine (Temporal or a simple Postgres-backed queue in Phase 0) |
| Agents | Four specialist LLM agents with narrow tools | One model gateway, per-agent system prompt, tool allow-list, token budget |
| Knowledge | Pre-built indexes so agents don't crawl live systems each time | OpenSearch (BM25 + k-NN) or pgvector; Neo4j or Postgres for the graph |
| Connectors | Read (and later write) each source in one standard way | Each source is an MCP server exposing `search`, `get`, `links`, `history` tools |
| Model gateway | One place for model choice, redaction, logging, cost limits | Routes to an approved model per data class (see doc 04) |

## 1.2 Why a pipeline of agents and not one big agent

- **Each step has a different failure mode.** Finding files is a recall problem. Validating is a precision problem. Writing is a quality problem. Safety is a compliance problem. Separate agents get separate prompts, tools and checks.
- **Evidence is passed, not re-derived.** Each agent writes a typed handoff record (doc 02). The next agent works from that record, which also becomes the audit trail.
- **Loops are bounded.** Validator can send the Locator back once or twice for missing pieces; Safety can send the Responder back. The orchestrator caps loops so the answer stays fast.
- **Parallel where possible.** The Locator fans out to all connectors at the same time.

## 1.3 Request flow (sequence)

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer
    participant OR as Orchestrator
    participant L as Locator
    participant V as Validator
    participant R as Responder
    participant S as Safety
    participant K as Index + Trace graph
    participant C as Connectors

    Dev->>OR: Task "Implement CB-48213" (+ repo, branch, variant)
    OR->>OR: Resolve user identity, permissions, project scope
    OR->>L: LocateRequest(REQ-ID, task text, scope)
    L->>K: Graph walk from REQ-ID (parents, children, tests, CRs)
    L->>K: Hybrid search on requirement text + signals
    L->>C: Live fetch of top hits (latest version)
    L-->>OR: ArtifactBundle (ranked, with reasons)
    OR->>V: Validate(ArtifactBundle)
    V->>C: Check baselines, statuses, link targets
    alt Gaps found that Locator can fix
        V-->>OR: NeedMore(missing items)
        OR->>L: Targeted re-locate (max 2 loops)
    end
    V-->>OR: ValidatedBundle + findings
    OR->>R: Respond(task, ValidatedBundle)
    R-->>OR: Draft (answer / patch / tests / trace links), each claim cited
    OR->>S: Review(Draft, ASIL, CAL, project rules)
    alt Blocking findings
        S-->>OR: Findings
        OR->>R: Revise (max 2 loops)
    end
    S-->>OR: SafetyReport (pass / pass-with-notes / escalate)
    OR-->>Dev: Result + evidence pack + safety report
    Dev->>OR: Accept / edit / reject (feedback stored)
```

## 1.4 Speed budget

The target is a first useful answer in under 2 minutes for a typical requirement.

| Step | Target | How |
|---|---|---|
| Identity + scope | < 1 s | Cached SSO token and group map |
| Locate | 10–30 s | Pre-built index and graph; live fetch only for the top 20–50 hits; all connectors in parallel |
| Validate | 10–20 s | Mostly deterministic graph checks; LLM only to judge content consistency |
| Respond | 20–60 s | Stream the answer to the user as soon as it starts |
| Safety | 10–30 s | Rule checks first (cheap), then LLM review on the diff only |

Results stream to the user step by step, so the engineer sees the artifact list after ~20 s
even before the draft is ready.

## 1.5 Deployment view

```mermaid
flowchart LR
    subgraph Corp[Company network / private cloud VPC]
        subgraph K8s[Kubernetes namespace: magicagents]
            GW[API gateway]
            ORC[Orchestrator]
            AGT[Agent workers]
            CONN[Connector pods<br/>one per source]
            ING[Ingestion workers<br/>schedulers + webhooks]
        end
        DB[(Postgres<br/>tasks, audit, graph)]
        OS[(OpenSearch<br/>text + vectors)]
        OBJ[(Object store<br/>artifact cache)]
        VAULT[Secrets vault]
        LLMON[On-prem model<br/>GPU nodes — optional]
    end
    REG[Approved regional<br/>cloud model endpoint]
    GW --> ORC --> AGT --> CONN
    ING --> CONN
    CONN --> DB & OS & OBJ
    AGT --> LLMON
    AGT -. private link, EU region .-> REG
    CONN --> VAULT
```

Everything except the optional cloud model endpoint runs inside the company network. The
cloud endpoint, if used, is reached over a private link in an approved region and is only
allowed for data classes the policy permits (doc 04).

## 1.6 Technology choices (initial, all replaceable)

| Concern | Proposal | Alternative |
|---|---|---|
| Language | Python for agents and connectors | TypeScript |
| Tool protocol | Model Context Protocol (MCP) servers per source | Plain REST + OpenAPI tool specs |
| Workflow | Temporal | Celery / Postgres queue for Phase 0 |
| Search | OpenSearch hybrid (BM25 + k-NN) | Postgres + pgvector |
| Graph | Postgres tables (Phase 0–1), Neo4j when queries get deep | Memgraph |
| Code parsing | tree-sitter (C, C++, Python), ARXML via lxml/autosar schema, DBC/LDF parsers | clangd index |
| Model | Claude via Amazon Bedrock or Google Vertex AI in an EU region, or an on-prem open-weight model for restricted data | Mix by data class |
| Observability | OpenTelemetry traces per task and per agent step | — |
