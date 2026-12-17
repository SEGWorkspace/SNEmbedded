# 3. Connectors, ingestion and indexing

Agents should not crawl live systems on every question. That is slow and loads servers
the whole company depends on. Instead, connectors keep a **search index** and a
**traceability graph** up to date, and agents do a small number of live reads only to
confirm the latest version of the top results.

## 3.1 One connector shape for every source

Each connector is a small service (an MCP server) with the same tool set:

| Tool | Purpose |
|---|---|
| `search(query, filters)` | Native search in the source (for freshness and for items not yet indexed) |
| `get(id, version?)` | Read one artifact with its metadata |
| `links(id)` | Outgoing and incoming trace links |
| `history(id)` | Versions, baselines, who changed what |
| `list_changed(since)` | Incremental sync for ingestion |
| `permissions(id, user)` | Can this user read this item? |
| `write_*` (later, gated) | Comment, create link, create branch / merge request |

Connectors run with a **service account that has read-only rights**, and every agent call
is also checked against the **requesting user's** rights (doc 04).

## 3.2 Source by source

| Source | What we read | How (verify against the org's installed version) | Sync |
|---|---|---|---|
| **Git** (GitLab, Bitbucket, Gerrit, GitHub Enterprise) | Code, ARXML, DBC/LDF/FIBEX, build files, MR/PR discussions, commit messages with REQ-IDs | Mirror clone + server REST API for MRs; webhooks on push | Webhook on push; nightly full verify |
| **codebeamer** | Requirements, test cases, test runs, CRs, defects, baselines, trackers, associations / references, ASIL fields | codebeamer REST API (v3); tracker schemas read once to map fields | Poll `modifiedAt` every 5–15 min; baseline snapshot on release |
| **PTC Windchill PLM** | Parts, BOM, documents, change notices, CAD metadata | Windchill REST Services (OData) | Poll changes every 30–60 min |
| **PTC Windchill RV&S (Integrity)** | Requirements docs, test specs, change packages, source projects | RV&S REST / OSLC services or the `im`/`si` CLI on a jump host | Poll; full import per project baseline |
| **Enterprise Architect** | Blocks, components, ports, interfaces, state machines, sequence diagrams, requirement elements, connectors, tagged values | Read the repository DB directly (SQL Server / Oracle / `.qea`) with a read-only user, or Pro Cloud Server OSLC REST; diagrams exported as images for vision models | Nightly; on demand per package |
| **SharePoint** | Specs (Word, PDF, Excel), meeting minutes, safety plans, customer documents | Microsoft Graph API (Sites, Drives, delta queries), app-only auth with `Sites.Selected` | Graph delta query every 15–30 min |
| **Others** | Jira, Polarion, IBM DOORS / DOORS Next, Artifactory (build artifacts), Jenkins / GitLab CI (test results), Vector tools exports (CANdb, vTESTstudio) | Same connector template | Per source |

### Parsing and chunking per artifact type

| Artifact | Parser | Chunk unit |
|---|---|---|
| C / C++ | tree-sitter + compile_commands.json | Function, struct, macro; with file path, symbol, callers |
| ARXML | AUTOSAR schema-aware XML parse | SWC, port, interface, data element, signal, PDU, ECU instance |
| DBC / LDF | dedicated parsers (e.g. `cantools`) | Message, signal (with factor, offset, unit, cycle) |
| codebeamer item | JSON from API | One item; description + fields + links |
| EA element | SQL over `t_object`, `t_connector`, `t_objectproperties` | Element + tagged values + connectors |
| Word / PDF spec | Structure-aware extraction (headings, tables, requirement IDs by regex) | Section; tables kept whole |
| Excel | Sheet → table rows with header context | Row groups |
| Diagrams | Export PNG + element list from model | Diagram + its elements |

Every chunk keeps: `source`, `id`, `version/commit`, `uri`, `project`, `release/baseline`,
`variant`, `ASIL/CAL`, `acl_ref`, `ingested_at`.

## 3.3 Traceability graph

The graph is the most valuable asset in the system. It joins artifacts from different tools
into one model so a single query answers "what is linked to this requirement, everywhere".

```mermaid
graph LR
    SR[Stakeholder / customer req<br/>SharePoint, codebeamer] -->|derives| SYS[System req<br/>codebeamer]
    SYS -->|refines| SWR[Software req<br/>codebeamer / RV&S]
    SYS -->|allocated_to| ARCH[Architecture element<br/>EA block / component]
    SWR -->|satisfied_by| ARCH
    ARCH -->|realised_by| SWC[SWC / ARXML]
    SWC -->|implemented_in| CODE[Code unit<br/>Git file + symbol]
    SWR -->|implemented_in| CODE
    SWR -->|verified_by| TC[Test case<br/>codebeamer]
    TC -->|executed_as| TR[Test run / result<br/>CI, codebeamer]
    CODE -->|changed_by| COMMIT[Commit / MR<br/>Git]
    COMMIT -->|references| CR[Change request / defect]
    CR -->|affects| SWR
    SG[Safety goal / CS goal<br/>HARA, TARA] -->|decomposes_to| SYS
    SIG[Signal<br/>DBC / ARXML] -->|used_by| SWC
    SWR -->|mentions| SIG
    PART[Part / ECU HW<br/>Windchill] -->|hosts| SWC
```

### Node and edge sources

- **Explicit links** from the tools (codebeamer associations, EA connectors, RV&S relationships, Windchill references) are imported as-is with `confidence = 1.0`.
- **ID mentions** found by regex in commit messages, code comments (`@req CB-48213`), MR titles, documents get `confidence = 0.9`.
- **Inferred links** (same signal name, matching interface, semantic similarity) get `confidence < 0.8`, are marked `inferred`, and are **never** shown as real trace links. They are suggestions the Trace gardener proposes for a human to confirm in the source tool.

### Identity resolution

The same thing has different names in different tools (`VehSpd`, `VehicleSpeed`, `veh_spd_kph`).
A **concept table** maps aliases to one canonical entity, seeded from ARXML/DBC and
curated by engineers. This is a quick-win task for Phase 1.

### Versioning

Nodes are versioned by source version / commit / baseline. A query always runs against a
**scope**: a release baseline, a branch, or "latest". This avoids answers that mix R3.0
requirements with R3.1 code.

## 3.4 Index design

- **Hybrid search:** BM25 for exact identifiers (signal names, IDs, error codes) plus dense vectors for meaning. Engineering text is full of identifiers, so BM25 matters as much as vectors.
- **Filters first:** project, release, variant, ASIL, source, and ACL are filters, applied before ranking.
- **Re-ranking:** a cross-encoder or the LLM re-ranks the top 50 per source.
- **Embeddings run inside the network** (on-prem embedding model), so raw text does not leave for indexing.

## 3.5 Freshness and correctness

| Mechanism | Purpose |
|---|---|
| Webhooks / delta queries | Near-real-time updates where the source supports it |
| `ingested_at` + source `modified_at` on every chunk | Agents see how old a hit is |
| Live re-read of top hits at answer time | The answer cites the current version, not the indexed copy |
| Nightly reconciliation | Count and checksum compare per source; alerts on drift |
| Tombstones | Deleted or restricted items are removed from index and graph within one sync cycle |

## 3.6 Load protection

- Rate limits per connector, agreed with each tool's admin.
- Initial bulk import runs off-hours, per project.
- Read from replicas where available (EA DB replica, Git mirrors).
