# MagicAgents

A multi-agent AI assistant for automotive Tier-1 engineering. A developer gives it a task
and a requirement ID (for example `CB-48213` from codebeamer). The agents find every
related artifact across Git, codebeamer, PTC, Enterprise Architect and SharePoint, check
that the data and the traceability are consistent, draft the answer or the change, run a
safety and compliance review, and hand back a result the engineer can accept in minutes
instead of hours.

> **Status: design and plan.** This folder holds the architecture and the roadmap. No
> production code yet. Phase 0 in the [roadmap](docs/06-roadmap.md) is the first build.

## The idea in one picture

```mermaid
flowchart LR
    Dev([Developer<br/>task + REQ-ID]) --> O[Orchestrator]
    O --> L[Locator agent<br/>find artifacts]
    L --> V[Validator agent<br/>check data + trace]
    V --> R[Responder agent<br/>answer / change]
    R --> S[Safety agent<br/>ISO 26262 · ASPICE · 21434]
    S -->|pass| Out([Result to developer<br/>with evidence pack])
    S -->|findings| R
    V -->|gaps| L
    subgraph Knowledge layer
        IDX[(Search index<br/>text + vectors)]
        TG[(Traceability graph)]
    end
    L -.-> IDX
    L -.-> TG
    V -.-> TG
    subgraph Connectors
        G[Git] --- CB[codebeamer] --- PTC[PTC Windchill / RV&S] --- EA[Enterprise Architect] --- SP[SharePoint]
    end
    Connectors --> IDX
    Connectors --> TG
```

## What engineers get

| Today (manual) | With MagicAgents |
|---|---|
| Open codebeamer, read the requirement, follow links by hand | Requirement, parents, children, tests and change requests arrive as one bundle |
| `grep` several repos to find where a signal or function lives | Locator returns ranked files, functions, ARXML elements and EA blocks with reasons |
| Check by hand that the test covers the requirement | Validator lists missing links, stale baselines and ASIL mismatches |
| Write the change, the test and the review note | Responder drafts all three, each claim citing its source |
| Wait for the safety reviewer to spot problems | Safety agent pre-screens against ISO 26262, ASPICE and ISO/SAE 21434 rules first |

## Documents

1. [Architecture](docs/01-architecture.md): layers, components, deployment view, request flow.
2. [Agents and handoffs](docs/02-agents.md): each agent's job, inputs, outputs, tools, and the handoff contract.
3. [Connectors, ingestion and indexing](docs/03-connectors-and-indexing.md): how each source is read, the traceability graph, freshness.
4. [Security, access control and data residency](docs/04-security-and-deployment.md): permissions, on-prem options, audit.
5. [Human in the loop](docs/05-human-in-the-loop.md): where people approve, and why.
6. [Roadmap and quick wins](docs/06-roadmap.md): phased plan with time-saving targets.
7. [Risks and mitigations](docs/07-risks.md).

## Design principles

1. **Cite everything.** Every statement the system makes points to an artifact, a version and a link. No citation, no claim.
2. **Read-only first.** Agents read the source systems. Writes (a branch, a codebeamer comment, a link) come later and always through a human approval.
3. **The user's permissions, never more.** An agent sees only what the requesting engineer can see in the source tool.
4. **Assist, don't certify.** The safety agent pre-screens. A qualified human still signs off any safety work product (see ISO 26262-8 §11 tool confidence in [risks](docs/07-risks.md)).
5. **Data stays where the company says.** The model can run on-prem or in an approved regional cloud. See [security](docs/04-security-and-deployment.md).
6. **Small, swappable parts.** Each connector is a standalone service with one tool interface (MCP), so a new source is a new connector, not a new system.
