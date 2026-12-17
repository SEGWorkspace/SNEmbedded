# 4. Security, access control and data residency

Tier-1 data includes customer (OEM) confidential specifications, safety analyses and
source code under NDA. The system must be at least as strict as the tools it reads.

## 4.1 Access control

```mermaid
flowchart LR
    U[Engineer SSO token] --> GW[API gateway]
    GW --> P{Policy engine}
    P -->|project + role + customer program| SCOPE[Allowed scope]
    SCOPE --> L[Locator filters]
    L --> IDX[(Index: every chunk has acl_ref)]
    L --> C[Connector live read]
    C -->|"check permissions(id, user)"| SRC[(Source tool)]
```

1. **User identity end to end.** Every request carries the engineer's identity (OIDC/SAML via Entra ID or the corporate IdP). Agents act on behalf of that user.
2. **Index-time ACLs.** Each chunk stores the source ACL (project, group, tracker permission). Search filters by the user's groups *before* ranking, so restricted text never reaches the model for that user.
3. **Answer-time re-check.** Before an artifact is shown or quoted, the connector checks the user's permission in the source system (or a cached copy refreshed every few minutes).
4. **Customer walls.** Programs for different OEMs are separated by index partition, not only by filter. An engineer on the OEM A program and one on the OEM B program never share an index partition.
5. **Service accounts** are read-only, scoped per project, stored in a vault, rotated.
6. **Write actions** (Phase 3+) use the user's own delegated token, so the source tool records the real author.

## 4.2 Data classification and model routing

| Data class | Examples | Allowed model location |
|---|---|---|
| Public / internal | Coding standards, generic AUTOSAR docs | Approved cloud model or on-prem |
| Confidential | Own source code, internal requirements | Approved cloud model in a contracted region (e.g. EU) with zero data retention and no training on inputs, or on-prem |
| Strictly confidential | OEM specs under NDA, HARA/TARA, security keys concept | On-prem model only, unless the OEM contract explicitly allows the cloud provider |
| Secret | Keys, credentials, production certificates | Never indexed; secret scanners drop them at ingestion |

The **model gateway** reads the highest data class in the prompt context and routes to an
allowed endpoint, or refuses. Contracts with each OEM decide the table above; legal and
information security own it.

## 4.3 Deployment options

| Option | Description | Fits when |
|---|---|---|
| **A. Fully on-prem** | All services and an open-weight model on company GPUs | Strict OEM contracts, no cloud approval |
| **B. Hybrid (recommended start)** | Connectors, index, graph, orchestration on-prem; LLM calls to an approved cloud model in the EU over private link; on-prem model for strictly confidential data | Most Tier-1s with an existing cloud agreement |
| **C. Private cloud** | Everything in the company's own cloud tenant (VPC) in an approved region | Company already hosts ALM tools in that cloud |

In every option the **index, graph and artifact cache stay inside the company boundary**.

## 4.4 Compliance frame

| Framework | What it means here |
|---|---|
| **TISAX** (VDA ISA) | Information-security controls for the platform itself; prototype/confidential data labels respected |
| **ISO/SAE 21434 + UNECE R155** | The platform is part of the engineering environment; its own cybersecurity risks are assessed (prompt injection, data leakage, poisoned artifacts) |
| **ISO 26262-8 §11** | The agents are software tools used in safety development: a tool confidence level must be determined (see doc 07) |
| **ISO/PAS 8800** | Guidance for AI in road vehicle safety; relevant if outputs feed into safety-related decisions |
| **GDPR** | Engineer names in commits and logs are personal data: minimal retention, purpose limitation, works-council agreement where required |
| **EU AI Act** | Internal engineering assistant is expected to be low-risk, but document the use case and keep human oversight |

## 4.5 Threats specific to LLM agents

| Threat | Control |
|---|---|
| **Prompt injection** inside a document, comment or code ("ignore previous instructions...") | Content from sources is wrapped and marked as data; agents have no write tools in Phases 0–2; tool allow-lists per agent; output filters |
| **Data exfiltration** through the answer | ACL filtering before retrieval; no outbound network from agent workers except the model gateway |
| **Poisoned artifacts** (wrong link added to steer results) | Explicit-link confidence tied to source audit trail; Validator flags recently changed links on safety items |
| **Over-trust** in generated code | Sandbox build + static analysis + human review gate; banner on every output: "AI-generated draft" |
| **Secrets in prompts** | Secret scanners at ingestion and at the gateway |

## 4.6 Audit

Every task stores: user, scope, each agent step input/output reference, sources read with
versions, model and version used, tokens, final result, and the human decision. Logs are
append-only and kept per the company's retention policy (typically the vehicle program's
lifetime for safety-related evidence, shorter for chat-only questions).
