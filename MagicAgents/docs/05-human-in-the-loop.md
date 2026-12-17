# 5. Human in the loop

The goal is to remove searching and copy-paste work, not engineering judgement. People
stay in control at the points where a mistake would be expensive or where a standard
requires an accountable person.

## 5.1 Approval points

```mermaid
flowchart LR
    T([Task]) --> L[Locate] --> V[Validate] --> R[Respond] --> S[Safety]
    V -.->|H1: scope unclear or<br/>requirement not approved| U1{{Developer}}
    S --> U2{{H2: Developer<br/>accepts / edits / rejects}}
    U2 -->|patch accepted| MR[Merge request opened<br/>as the developer]
    MR --> U3{{H3: Normal code review<br/>+ CI gates}}
    S -.->|escalate| U4{{H4: Safety / Cybersecurity<br/>manager}}
    U2 -->|trace links proposed| U5{{H5: Requirement owner<br/>confirms links in codebeamer}}
```

| Point | Who | When | What they decide |
|---|---|---|---|
| **H1** Scope check | Developer | Validator finds the requirement obsolete, unapproved, or the scope ambiguous | Continue, change scope, or stop |
| **H2** Accept draft | Developer | Every result | Accept, edit, or reject; reason captured as feedback |
| **H3** Code review | Reviewer(s) | Any patch | Same review and CI gates as human-written code; AI drafts get the label `ai-assisted` |
| **H4** Safety escalation | Safety manager / Cybersecurity manager | Safety agent verdict `escalate` or `block` | Whether a safety/security analysis update is needed |
| **H5** Trace link confirmation | Requirement owner | Responder or Trace gardener proposes new links | Confirm in the source tool; only then do links count as real |

## 5.2 What the system never does on its own

- Merge to a shared branch, approve a merge request, or change a baseline.
- Change requirement text, status, ASIL, or any safety attribute.
- Close a defect or a change request.
- Mark a test as passed.
- Send anything outside the company (customer portals, email to OEMs).

## 5.3 Making review fast

Human review is only a time saver if it is quick. Every result comes with:

- a **one-screen summary** (what was found, what was changed, open questions);
- an **evidence pack**: clickable links to each cited artifact at the exact version;
- a **confidence and coverage panel**: how many requirements, tests and design elements were found and validated;
- a **diff view** for patches with the requirement text shown next to the changed lines;
- the **safety report** with each finding pointing to a clause and a line.

## 5.4 Feedback loop

Accept/edit/reject actions and their reasons are stored and used to:

- tune ranking (which sources and link types matter per task type);
- grow the alias/concept table;
- find prompts or rules that cause repeated rejections;
- report time saved per team (see roadmap KPIs).
