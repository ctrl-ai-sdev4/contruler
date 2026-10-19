# Policy Decision Engine — Open Questions

> Status: ACTIVE | Updated: 2026-10-17
> Scope: questions that affect Policy rules or the Decision Engine. System-wide questions (interception, state ordering, audit schema, second framework) are tracked by the team (OQ-01–04, 14–16, 18; numbers kept).
> Owners (ADR-025): A = Adapter + Enforcement, B = Profile Server + DB, C = Execution Evaluation (ARSF), D = Policy Decision Engine + Admin Console. "Risk" / "Context" below = C.
> An unresolved item must not be silently treated as an approved design by an AI assistant.

## Priority labels

- **P0** blocks reliable PoC implementation or security correctness.
- **P1** needed before feature completion.
- **P2** can follow after the first vertical slice.

| ID | Priority | Open question | Proposed owner | How to close / evidence |
|---|---|---|---|---|
| OQ-05 | P0 | What is the exact final Decision resolver precedence when rules disagree? | Decision/Admin | Conflict table + deterministic tests. **Prototype 2026-10-17:** `resolver/resolve.py` (DENY first, family order AUTH → INV → TRJ → UNC, INDETERMINATE → ESCALATE, evaluation problem → fail-closed DENY); team confirmation pending |
| OQ-06 | P0 | What happens when OPA, evidence lookup or state storage fails/times out? | Decision + Enforcement | Written fail-closed matrix + outage simulation |
| OQ-07 | P0 | For ESCALATE, who approves, what is the binding approval scope, and how does execution resume? | Decision/Admin | Signed/bound approval contract and replay test |
| OQ-08 | P1 | For TRANSFORM, what is allowed to change, who validates it, and is re-evaluation mandatory? | Decision + Enforcement | Before/after action contract + escape tests |
| OQ-09 | P1 | Exact definitions: Authorization vs Hard Boundary vs Security Invariant? | Policy owners | Glossary + examples and non-examples for each |
| OQ-10 | P1 | Which policy family owns data-flow, transition, threshold and uncertainty checks? | Policy + Risk | Rule matrix with owners and priority |
| OQ-11 | P1 | Which evidence is *actually available* from Hermes/Gmail MCP (recipient, classification, provenance, prior reads)? | Context + Risk | Evidence inventory: source, freshness, trust, missing behavior. **Progress 2026-10-17:** PEI v1.1 field meanings in `contract/필드_사전_v1.1.md`; inspect real values with `tools/trace_scenario.py` |
| OQ-12 | P1 | How is Gmail message sensitivity determined without unverified claims or LLM as final authority? | Risk/Policy | Conservative classification spec and scenario tests. **Progress 2026-10-17:** ARSF classifies per call (`returned_sensitivity`); Engine aggregation in ADR-028. Search results give `[]` (OQ-23) |
| OQ-13 | P1 | OPA topology: embedded vs sidecar vs service; rules/version distribution? | Decision/Admin | Latency, deployment and failure cost comparison |
| OQ-17 | P2 | Which enterprise authorization attributes come from IdP/CRM/ticket system rather than inferred context? | Context + Policy | Source-of-truth mapping; unavailable values explicit |
| OQ-19 | P1 | How do we control confidential information that reaches the agent outside tool calls (memory, RAG, other agents) and is then sent externally? Current rules only see tool-read data (CARRIES at ID level); content copied into a mail body needs ARSF `recurrences`. Options: destination allowlist (implemented, AUTH-HB-050), session taint from per-datum sensitivity (Decision Engine can compute for tool-read data; non-tool sources need Host labels), Host input-provenance labels, content inspection (fingerprint/classifier, result-only to Decision Engine). Not requesting a new ARSF field now; session taint deferred for over-blocking. **2026-10-17:** an edge-class based inference exists but is off in Core (ADR-030); Enterprise opt-in | Decision + ARSF + Host | Per-call sensitivity arrived 2026-10-17 (ADR-028); per-datum sensitivity and `recurrences` still absent. Measure over-escalation with ADR-030 on (strict profile) before changing the Core default. Decide after those; measure over-escalation on scenarios; team call on whether content inspection is in CTRL+AI scope |
| OQ-20 | P1 | Which Enterprise settings are required to be explicitly declared (ADR-026): `tool_policy` only, or every AUTH-HB setting (operation, resource, limits, destination)? | Decision/Admin | Per-setting analysis: does an empty declaration have a safe meaning for each |
| OQ-21 | P1 | When a required Enterprise setting is undeclared: evaluation unavailable (503) or ESCALATE with `POLICY_NOT_CONFIGURED`? | Decision/Admin | Compare Guard fail-closed handling vs operator experience |
| OQ-22 | P1 | Does the Control Plane (Admin Console) publish a required-key list and reject a Policy Release that lacks declarations (ties to ADR-024)? | Decision/Admin + Control Plane | Release validation spec |
| OQ-23 | P1 | ARSF returns `returned_sensitivity: []` for search results (IDs only, no content). Treat as "unknown" (current: partial unknown → TRJ-010 INDETERMINATE → ESCALATE) or as "no sensitive content"? **Proposal 2026-10-20 (D):** read `[]` by the kind of call that produced it, using the trajectory tool's `static_action`. DISCOVER-only calls (search, list) → "unknown": the result carried IDs and snippets, not the records, so nothing was classified. READ calls (single-item fetch, batch fetch) → "none": the whole record was read and no declared shape matched. Mixed or unknown action → "unknown". Rationale: ARSF's own why says "no category means no reading, never PUBLIC" — for a search that is literally true (nothing was read), for a full read it means the classifier looked and found nothing. Effect: "search → send search-result ID external" stays ESCALATE; "read newsletter → forward" becomes ALLOW once `carries_origin` (EV request R2) lands. Risk: a READ tool whose classifier has no shape for a sensitive type returns `[]` and is then ALLOWed — mitigated by the per-type shape list being ARSF-owned and the ESCALATE cap staying for TRJ | C + D | ARSF answer to contract §8 Q11: confirm `[]` on a READ means "classifier ran over the full content". Then record as ADR and implement in `lib/sensitivity.rego` |
| OQ-24 | P1 | Deferred rules (AUTH-HB-060/070/090, TRJ-020/030/040/050) have no input source. Keep deferred, or add capability-based variants (ASSERTED side effects + executed history + Enterprise settings, capped at ESCALATE) as separate rules or Enterprise opt-in? AUTH-HB-070 out of scope? | D | Decide whether to relax original notes such as "`introduces_automation` alone does not MATCH"; record as ADR |
| OQ-25 | P1 | Decision Engine session history (TRJ-060/070 input) is in memory. Where is it persisted, and who owns it (Decision Event / Audit owner, API v0.2 OPEN-7)? | D + A | Storage choice and lookup failure behavior (current: LOOKUP_FAILED → INDETERMINATE) |
| OQ-26 | P2 | `policy/` documents are copies of Notion pages. Which side is edited from now on? | D | Recommendation: this repository is the source; Notion links only |

## Current focus — Decision & Policy

Done (2026-10-17): OPA/Rego prototype, fixture-based table tests, 12 rules implemented (see module README), PEI v1.1 fields wired into AUTH-HB-020/040, TRJ-010, TRJ-060, UNC-ES-010.

Next (recommendation, not a team decision):

1. Ask ARSF: OQ-23 and the remaining contract §8 questions.
2. Decide OQ-24 before writing any deferred-rule variant.
3. ~~UNC-ES-020~~ implemented 2026-10-20 (ADR-032). Same tool alone is not enough: the target (resource IDs or destinations) must overlap. Open: idempotency-key source.
4. With the Enforcement owner: fail-closed on missing Decision (OQ-06; API v0.2 OPEN-4).

## Question template

```markdown
### OQ-XX — Short description
- Priority:
- Owner:
- Status: OPEN | EXPERIMENTING | DECIDED
- Why it matters:
- Options:
- Needed evidence / experiment:
- Deadline or checkpoint:
- Decision / ADR link (when closed):
```

## Rules for closing questions

- A plausible AI explanation is **not** implementation evidence.
- Attach a reproducible test, interface contract, cited spec, or explicit team decision.
- When closed, write an ADR in `decisions.md` and update the affected `policy/` or `contract/` document.
