-- Additive migration. Existing Capability tables/data are not modified.
CREATE SCHEMA IF NOT EXISTS ctrlai_runtime;
CREATE TABLE IF NOT EXISTS ctrlai_runtime.schema_migrations (
    version integer PRIMARY KEY, checksum text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS ctrlai_runtime.runtime_sessions (
    session_key text PRIMARY KEY,
    company_id text NOT NULL, user_id text NOT NULL, device_id text NOT NULL,
    session_id text NOT NULL,
    generation text NOT NULL, state_version bigint NOT NULL DEFAULT 0,
    snapshot_version integer NOT NULL DEFAULT 1,
    payload jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (company_id, user_id, device_id, session_id)
);
CREATE TABLE IF NOT EXISTS ctrlai_runtime.runtime_evaluations (
    evaluation_id text PRIMARY KEY,
    session_key text NOT NULL REFERENCES ctrlai_runtime.runtime_sessions(session_key),
    call_id text NOT NULL, body_hash text NOT NULL,
    request_bytes bigint NOT NULL CHECK (request_bytes >= 0),
    status text NOT NULL CHECK (status IN ('RECEIVED','RESOLVING_PROFILE',
      'PROFILE_READY','EVALUATING','PEI_READY','RESULT_RECORDED','FAILED')),
    payload jsonb NOT NULL,
    active_pin jsonb,
    decision_context jsonb,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (session_key, call_id)
);
CREATE INDEX IF NOT EXISTS runtime_pending_jobs ON ctrlai_runtime.runtime_evaluations
    (updated_at) WHERE status IN ('RECEIVED','RESOLVING_PROFILE','PROFILE_READY','EVALUATING');
CREATE TABLE IF NOT EXISTS ctrlai_runtime.runtime_call_history (
    evaluation_id text PRIMARY KEY REFERENCES ctrlai_runtime.runtime_evaluations(evaluation_id),
    session_key text NOT NULL REFERENCES ctrlai_runtime.runtime_sessions(session_key),
    call_index bigint NOT NULL, payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (session_key, call_index)
);
CREATE TABLE IF NOT EXISTS ctrlai_runtime.runtime_decisions (
    evaluation_id text PRIMARY KEY REFERENCES ctrlai_runtime.runtime_evaluations(evaluation_id),
    session_key text NOT NULL REFERENCES ctrlai_runtime.runtime_sessions(session_key),
    pei_hash text NOT NULL,
    context jsonb NOT NULL, policy_data jsonb NOT NULL,
    build_id text NOT NULL,
    pd_outcome jsonb, history_records jsonb NOT NULL DEFAULT '[]'::jsonb,
    control_payload jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS runtime_decisions_history ON ctrlai_runtime.runtime_decisions
    (session_key, created_at, evaluation_id);
