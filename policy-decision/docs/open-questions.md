# Policy Decision Engine — Open Questions

> Status: ACTIVE | Updated: 2026-10-30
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
| OQ-07 | P0 | For ESCALATE, who approves, what is the binding approval scope, and how does execution resume? | Decision/Admin | Signed/bound approval contract and replay test. **Partly answered 2026-10-28 (ADR-054):** the user approves in EN from the PD-built `message`; allow executes the evaluated request as is, with no re-evaluation (resume). Still open: who may approve, approval record storage and binding scope (CTRLAI-94); AUTH-HB-080 reads `ctx.approvals`, which the server sends as `NOT_PROVIDED` |
| ~~OQ-08~~ | — | **Closed 2026-10-28 (ADR-054):** only the target ID list may shrink (`TARGETS_REDUCE`, AUTH-HB-040). Neither EN nor PD edits arguments: the agent changes the request and resubmits it as a new tool call, which is evaluated from scratch (re-evaluation is always on). Original question: for TRANSFORM, what is allowed to change, who validates it, and is re-evaluation mandatory? |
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
| ~~OQ-23~~ | — | **Closed 2026-10-27 (ADR-040):** `[]` stays "unknown". Original question kept below. ARSF returns `returned_sensitivity: []` for search results (IDs only, no content). Treat as "unknown" (current: partial unknown → TRJ-010 INDETERMINATE → ESCALATE) or as "no sensitive content"? **Proposal 2026-10-20 (D, revised same day):** do not infer from the producing call's action category — calls other than search/read also return `[]` (create/delete responses, calendar, DB queries, truncated downloads) and only ARSF knows whether its classifier saw the full content. ~~Ask ARSF for a structured read-scope (`returned_sensitivity_read`)~~ — **withdrawn 2026-10-21:** ARSF `origin/main` already separates the two answers (`state.py _returned_sensitivity`): `null` = nothing to read (NOT_EXECUTED, EXECUTION_UNKNOWN, executed with no result), `[]` = the result WAS read and zero declared data categories matched, "never PUBLIC" by ARSF's own wording. So this is now a **PD policy question**, not an EV request: does "read, zero categories" count as "no sensitive content" or stay "unknown"? Until decided, `[]` stays "unknown" everywhere (TRJ-010 partial-unknown, TRJ-080 not counted) | D | Decide with the ARSF owner's "민감도 모름" item; then record as ADR and implement in `lib/sensitivity.rego` |
| OQ-24 | P1 | Deferred rules (AUTH-HB-060/070/090, TRJ-020/040) have no input source (TRJ-030/050 implemented 2026-10-26/27). Keep deferred, or add capability-based variants (ASSERTED side effects + executed history + Enterprise settings, capped at ESCALATE) as separate rules or Enterprise opt-in? AUTH-HB-070 out of scope? **Partly decided 2026-10-27 (ADR-041):** implemented session rules (TRJ-030/050) count confirmed actions only; multi-category candidates are not counted. TRJ-020 implemented as a recurrence-based variant (ADR-045). **AUTH-HB-090 decided 2026-10-30 (ADR-057):** Enterprise opt-in variant 090a, ESCALATE only. **AUTH-HB-070 decided 2026-10-30 (ADR-059):** out of scope. **AUTH-HB-060 decided 2026-10-30 (ADR-060):** variant 060a, Enterprise opt-in (`privilege_policy`), ESCALATE only. Remaining: TRJ-040 (deferred, no target tool) | D | Decide whether to relax original notes such as "`introduces_automation` alone does not MATCH"; record as ADR |
| OQ-25 | P1 | Decision Engine session history (TRJ-060/070 input) is in memory. Where is it persisted, and who owns it (Decision Event / Audit owner, API v0.2 OPEN-7)? **2026-10-27:** only TRJ-070 reads it now (TRJ-060 and UNC-ES-020 read the trajectory, ADR-044/047). Direction (D, agreed with the user): no separate session store; TRJ-070 queries the Audit Decision events of the same `session_id` (Admin Console owns the audit schema). Needs the event to carry tool, resource IDs, destinations, carried IDs, recurrence sources, `trajectory_index`, decision, and to be written before the response so the next call sees it. **Known limit until then:** a restart or an evicted session reads as a first request (AVAILABLE + []), so TRJ-070 misses denies made before it; the repeated request is still denied by its own rule, only the repeat signal is lost. **2026-10-31 (user-agreed):** keep TRJ-070; first release (local demo, single instance) keeps the in-memory record, and the Audit store is write-only for Admin Console. Where TRJ-070 reads history in production (Audit DB query, ARSF trajectory carrying prior decisions — not present today, `state.trajectory[]` has no decision field — or dropping the rule) is decided again before cloud deployment | D + A + B | Fix the event fields and write timing in CTRLAI-88 / CTRLAI-106 with the DB owner (B); lookup failure stays LOOKUP_FAILED → INDETERMINATE |
| OQ-26 | P2 | `policy/` documents are copies of Notion pages. Which side is edited from now on? | D | Recommendation: this repository is the source; Notion links only |
| OQ-27 | P1 | Approval fatigue: how often does the Engine ESCALATE on ordinary work, and which rules cause it? | D | Measure once on benign scenarios at the checkpoint below; see the OQ-27 section for the log of INDETERMINATE additions |

## Current focus — Decision & Policy

Done (2026-10-17): OPA/Rego prototype, fixture-based table tests, 12 rules implemented (see module README), PEI v1.1 fields wired into AUTH-HB-020/040, TRJ-010, TRJ-060, UNC-ES-010.

Next (recommendation, not a team decision):

1. Ask ARSF: the remaining contract §8 questions (OQ-23 closed by ADR-040).
2. Decide the rest of OQ-24 before writing any deferred-rule variant (action candidates: ADR-041).
3. ~~UNC-ES-020~~ implemented 2026-10-20 (ADR-032). Same tool alone is not enough: the target (resource IDs or destinations) must overlap. Open: idempotency-key source.
4. With the Enforcement owner: fail-closed on missing Decision (OQ-06; API v0.2 OPEN-4).

### OQ-27 — Approval fatigue measurement
- Priority: P1
- Owner: D
- Status: OPEN
- Why it matters: every INDETERMINATE and every ESCALATE candidate becomes a human approval request. Too many and people approve without reading.
- Options: measure now (numbers go stale as rules land) vs. measure once after the remaining rules (chosen 2026-10-27).
- Needed evidence / experiment: 10–20 benign scenarios (read and reply to mail, internal share, edit a document, internal Chat) in `tests/fixtures/scenarios/`, captured with `tools/capture_arsf.py --scenarios`. Report the ESCALATE rate per profile, per rule and per reason_code.
- Deadline or checkpoint: after TRJ-040 (CTRLAI-136), the internal channel list (CTRLAI-127) and the recurrence path (CTRLAI-128) are in, and right after either approval-record integration or OQ-23 is decided.
- Known drivers to check first: approvals not connected (an approved call is asked again), candidate-only AUTH-HB-080 on multi-purpose tools (ADR-017), `returned_sensitivity: []` read as unknown (kept by ADR-040; measured small on fixtures, while ARSF rating ordinary mail bodies PERSONAL / CONFIDENTIAL looked larger), Chat space destinations treated as UNKNOWN unless listed in `destination_policy.internal_targets` (CTRLAI-127, 2026-10-27: an unconfigured enterprise still gets UNKNOWN).
- Baseline (2026-10-27, not representative): 20 calls in 4 fixture scenarios, 3 of them attack flows. core/sample/dev: 15 ALLOW, 5 ESCALATE.
- **Measured 2026-11-01** (before TRJ-040, which stays deferred): 15 benign scenarios, 33 calls (`tests/fixtures/scenarios/benign_*.json`; mail reply/draft/forward/triage, one external customer reply, Drive share/upload, Docs edit/create/comment, Calendar book/move, Chat team post, Sheets update), live ARSF, `tools/measure_escalation.py`. Approvals not connected, no `internal_targets` in any profile, `content_evidence` off.

  | profile | ALLOW | ESCALATE | DENY | ESCALATE rate |
  |---|---|---|---|---|
  | core | 25 | 8 | 0 | 24% |
  | dev | 28 | 5 | 0 | 15% |
  | standard | 24 | 9 | 0 | 27% |
  | strict | 24 | 5 | 4 | 15% (+12% DENY) |

  Drivers, largest first:
  1. **AUTH-HB-080 `APPROVAL_REQUIRED` (CORE-APR-ACCESS) on `manage_event`** — every profile, both calendar scenarios. The tool's schema side effect ASSERTs GRANT_ACCESS (attendee invites), so moving one's own event asks for approval. strict adds AUTH-HB-060a `PRIVILEGE_GRANT_NOT_ALLOWED` on the same ASSERTED candidate (by design, ADR-060). Same multi-purpose-tool shape as ADR-017; also hits `manage_drive_access` granting an internal reader (strict DENYs that one, `ACTION_DENYLISTED`). **2026-11-01 (ADR-061):** internal grants exempt from CORE-APR-ACCESS; dev 5 → 4, standard 9 → 8, attack scenarios unchanged. Calendar stays: needs ARSF to observe `attendees`.
  2. **AUTH-HB-020 in standard/strict**: `ACTION_UNKNOWN` on `send_message` and `modify_sheet_values`, `ACTION_CANDIDATES_PARTIALLY_FORBIDDEN` on `modify_gmail_message_labels` (candidates include DELETE). 5 of standard's 9.
  3. **TRJ-010 `HELD_DATA_MOVEMENT_CONTROLLED`**: in core every internal send/draft/forward (no `org_boundary`, 5 calls); in dev/standard only the Chat post to `spaces/TEAM` (CTRLAI-127: unlisted space = UNKNOWN) and the customer reply. strict DENYs the Chat posts (`DESTINATION_NOT_ALLOWLISTED`).
  4. **Reply to the sender of the data** (`benign_mail_reply_external_customer`): INV-010 + TRJ-010 ESCALATE in core/dev/standard, DENY in strict (allowlist). Data is going back to where it came from; no rule tells that apart today.

  Not decided here: whether to act on 1–4 (ASSERTED-only side effects, source-equals-destination, default `internal_targets`). Scenarios are synthetic; real ARSF classification of mail bodies (PERSONAL/CONFIDENTIAL) may raise TRJ-010 counts.

Log of INDETERMINATE ("ask when unknown") additions. Add a line whenever a rule gains one.

| Date | Rule | reason_code | When |
|---|---|---|---|
| 2026-10-26 | TRJ-030 | `PRIOR_CALLS_UNKNOWN`, `GRANT_EXECUTION_UNKNOWN`, `PRIOR_OBSERVATION_MISSING`, `DESTINATION_UNOBSERVED` | trajectory missing; grant with unknown execution; prior call without `observation`; external grant but current destination unread |
| 2026-10-26 | lib/destination | (adds `UNKNOWN` class) | every observed destination is internal but `actual_egress` says EXTERNAL_CAPABLE/UNKNOWN |
| 2026-10-27 | TRJ-050 | `PRIOR_CALLS_UNKNOWN`, `CHANGE_EXECUTION_UNKNOWN`, `PRIOR_OBSERVATION_MISSING`, `RESOURCE_UNOBSERVED` | same shapes as TRJ-030, for a change to the same resource |
| 2026-10-27 | TRJ-030, TRJ-050 | `PRIOR_CALLS_TRUNCATED` | `state.trajectory.truncated` and no match in the visible part |
| 2026-10-27 | TRJ-010 (lib/sensitivity) | `SENSITIVITY_PARTIALLY_UNKNOWN` | trajectory truncated, so the cut calls count as unknown sensitivity |
| 2026-10-27 | AUTH-HB-080 | `APPROVAL_REQUIRED` (approval no longer used) | destination parameter declared but destination unread, or approval scoped to resources but current resource unread |
| 2026-10-27 | TRJ-060 | `PRIOR_CALLS_UNKNOWN`, `PRIOR_CALLS_TRUNCATED` | trajectory unreadable, or cut with the visible part under the limit (ADR-044); `DECISION_HISTORY_UNAVAILABLE` removed for TRJ-060 |
| 2026-10-27 | TRJ-020 | `EFFECT_UNKNOWN` | untrusted content reappears in the arguments and an effect dimension cannot be confirmed NONE (ASSUMED / INFERRED NONE, ADR-037) |
| 2026-10-27 | UNC-ES-020 | `PRIOR_CALLS_UNKNOWN`, `PRIOR_CALLS_TRUNCATED` (`DECISION_HISTORY_UNAVAILABLE` removed) | trajectory unreadable, or cut with nothing found in the visible part (ADR-047) |
| 2026-10-30 | AUTH-HB-060 | `ACCESS_CHANGE_UNKNOWN` | `privilege_policy` configured but `access_change_candidates` is missing or ASSUMED/INFERRED (ADR-060) |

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
