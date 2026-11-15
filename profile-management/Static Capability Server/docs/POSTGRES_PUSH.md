> 2026-11-06: 아래는 과거 검증·적용 기록입니다. 현재 자동 등록 설명은 ../../docs/Static_Capability_Server_v1.3.md를 참고하세요.

# PostgreSQL Push rollout — 2026-11-01

## Scope

Only files under Static Capability Server changed. Hermes and Metadata Module files,
including their settings, tokens and outbox, were not modified. No data was deleted.
Existing server-file backups are in work/db-push-backup.

## Changes

- PostgresPushStore shares the existing Push authentication, ordering and idempotency protocol.
- Migration 005 creates metadata_push_state, holding the durable protocol journal in PostgreSQL JSONB.
- A locked state row serializes concurrent delivery, including across server processes.
- Snapshot, Catalogue, Profile and delivery acknowledgement commit in the same transaction.
- Runtime reads normalized PostgreSQL tables and honors Push source availability.
- Duplicate ACKs survive restarts. Failures roll back both data and acknowledgement.
- Disconnect and empty complete snapshots deactivate publications without deleting history.
- Existing INACTIVE content can be reactivated on a newer, valid source event.
- Database mode is the default; JSON remains an explicit fixture-only option.

The state journal currently uses one JSONB row, retaining complete delivery history. This
preserves the prior protocol and serializes Push writes; large deployments should move
events and source cursors to dedicated journal tables with an explicit retention policy.

## Applied to the configured RDS

Migration 005 applied. Five real recorded Module events were replayed from its existing
outbox, without modifying that file or its acknowledged statuses. No synthetic test Tools
were inserted in RDS. Active Sources now contain HERMES_BUILTIN/hermes-local-agent:83 and
MCP/google_workspace:119 Tools. The earlier 123-Tool MCP Catalogue remains INACTIVE and
its Profiles are preserved. Two pre-Catalogue Profiles are also preserved.
Totals: 3 Snapshots, 3 Catalogues, 327 Profiles and 5 recorded Push events.
This is replay of captured events, not evidence of a new live Hermes collection.

## Validation

123 tests passed with no skips, including a disposable localhost PostgreSQL cluster.
Four new integration tests cover concurrent duplicates/restart, event conflicts/order,
empty/disconnected/reconnected Sources, historical content reactivation, full rollback,
and the actual Metadata Module sending 83 built-in + 123 fixture MCP Tools over HTTP.
No test databases were created on RDS.

A temporary real server on port 58001 connected to RDS: health/readiness 200, both ACTIVE
queries 200, and retry of a captured Push returned postgres-push/NO_CHANGE with unchanged
row counts. The verification server was stopped; it is not a persistent service.
Full regression log: work/db-push-verified-results.txt.

## Start

From this server directory:

```powershell
powershell -ExecutionPolicy Bypass -File .\start_push_test.ps1
```

Then restart Hermes for a new collection. If port 8000 has a prior server, stop that server
first. Database failures fail closed; no automatic JSON fallback.

## Read-only DB verification

```sql
SELECT c.source_key, c.status, c.tool_count, c.profile_count,
       COUNT(p.profile_id) AS actual_profiles
FROM public.capability_catalogues c
LEFT JOIN public.static_capability_profiles p USING (catalogue_id)
GROUP BY c.catalogue_id
ORDER BY c.created_at;

SELECT tool_origin, mcp_server_id, agent_id, created_at
FROM public.metadata_snapshots ORDER BY created_at DESC;

SELECT updated_at, (SELECT COUNT(*) FROM jsonb_object_keys(state->'events')) AS events
FROM public.metadata_push_state;
```
