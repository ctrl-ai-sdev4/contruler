-- Additive only. Capability and Runtime tables are not changed.
CREATE SCHEMA IF NOT EXISTS audit;
CREATE SCHEMA IF NOT EXISTS policy;
CREATE TABLE audit.schema_migrations (
 version integer PRIMARY KEY, checksum text NOT NULL,
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE audit.decisions (
 decision_id text PRIMARY KEY, evaluation_id text NOT NULL UNIQUE,
 company_id text NOT NULL, user_id text NOT NULL, device_id text NOT NULL,
 session_id text NOT NULL, session_ref text NOT NULL, call_id text NOT NULL,
 request_id text, decided_at timestamptz NOT NULL,
 decision text NOT NULL CHECK (decision IN ('ALLOW','DENY','ESCALATE','TRANSFORM')),
 reason_code text NOT NULL, rule_id text, fail_closed boolean NOT NULL,
 tool_name text NOT NULL, tool_origin text NOT NULL, mcp_server_id text, agent_id text,
 trajectory_index bigint, policy_version text NOT NULL,
 enterprise_version_no bigint, policy_apply_id bigint,
 summary_status text NOT NULL CHECK (summary_status IN ('AVAILABLE','PARTIAL','NOT_PROVIDED')),
 summary_schema_version integer NOT NULL, summary jsonb NOT NULL,
 projected_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX decisions_company_time ON audit.decisions(company_id,decided_at DESC,decision_id DESC);
CREATE INDEX decisions_owner_session ON audit.decisions(company_id,user_id,device_id,session_id,trajectory_index);
-- Rebuildable, safe status projection. Raw tagged Runtime DTOs are never exposed to Console.
CREATE TABLE audit.runtime_status (
 evaluation_id text PRIMARY KEY, company_id text NOT NULL, user_id text NOT NULL,
 device_id text NOT NULL, session_id text NOT NULL, session_ref text NOT NULL,
 call_id text NOT NULL, tool_name text NOT NULL, status text NOT NULL, control_status text,
 received_at timestamptz NOT NULL, execution text,
 failure_code text, source_updated_at timestamptz NOT NULL,
 projected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (execution IS NULL OR execution IN ('EXECUTED','NOT_EXECUTED','EXECUTION_UNKNOWN'))
);
CREATE INDEX runtime_status_company_time ON audit.runtime_status(company_id,received_at DESC,evaluation_id);
CREATE VIEW audit.projection_backlog AS
 SELECT s.company_id,count(*) AS pending
 FROM ctrlai_runtime.runtime_evaluations e
 JOIN ctrlai_runtime.runtime_sessions s USING(session_key)
 LEFT JOIN ctrlai_runtime.runtime_decisions d USING(evaluation_id)
 LEFT JOIN audit.runtime_status a USING(evaluation_id)
 WHERE a.evaluation_id IS NULL OR a.source_updated_at<greatest(e.updated_at,d.updated_at)
 GROUP BY s.company_id;
CREATE TABLE policy.enterprise_versions (
 company_id text NOT NULL, version_no bigint NOT NULL CHECK(version_no>0),
 config jsonb NOT NULL, sha256 text NOT NULL, core_version text NOT NULL,
 validation jsonb NOT NULL, note text NOT NULL, created_by text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(company_id,version_no)
);
CREATE TABLE policy.policy_applies (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 company_id text NOT NULL, to_version bigint NOT NULL,
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 applied_by text NOT NULL, note text NOT NULL CHECK(length(trim(note)) BETWEEN 1 AND 500),
 FOREIGN KEY(company_id,to_version) REFERENCES policy.enterprise_versions(company_id,version_no)
);
CREATE INDEX policy_applies_latest ON policy.policy_applies(company_id,id DESC);
CREATE FUNCTION audit.reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable record'; END;
$$;
CREATE TRIGGER immutable_decisions BEFORE UPDATE OR DELETE ON audit.decisions
 FOR EACH ROW EXECUTE FUNCTION audit.reject_change();
CREATE TRIGGER immutable_versions BEFORE UPDATE OR DELETE ON policy.enterprise_versions
 FOR EACH ROW EXECUTE FUNCTION audit.reject_change();
CREATE TRIGGER immutable_applies BEFORE UPDATE OR DELETE ON policy.policy_applies
 FOR EACH ROW EXECUTE FUNCTION audit.reject_change();
