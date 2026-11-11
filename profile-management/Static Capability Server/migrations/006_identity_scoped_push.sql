-- Apply after 003/004/005. Additive only: no historical owner assignment,
-- DELETE, global state rewrite or runtime migration execution.
BEGIN;
SELECT pg_advisory_xact_lock(hashtextextended('static-capability-migration-v6', 0));

CREATE TABLE IF NOT EXISTS public.metadata_source_connections (
    source_connection_id UUID PRIMARY KEY,
    company_id TEXT NOT NULL CHECK (length(company_id) BETWEEN 1 AND 128 AND company_id = btrim(company_id)),
    user_id TEXT NOT NULL CHECK (length(user_id) BETWEEN 1 AND 128 AND user_id = btrim(user_id)),
    device_id TEXT NOT NULL CHECK (length(device_id) BETWEEN 1 AND 128 AND device_id = btrim(device_id)),
    tool_origin TEXT NOT NULL CHECK (tool_origin IN ('MCP','HERMES_BUILTIN')),
    source_id TEXT NOT NULL CHECK (length(source_id) > 0),
    publisher_id TEXT NOT NULL,
    publisher_epoch TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(company_id,user_id,device_id,tool_origin,source_id)
);
CREATE TABLE IF NOT EXISTS public.metadata_push_state_v2 (
    source_connection_id UUID PRIMARY KEY REFERENCES public.metadata_source_connections(source_connection_id),
    state JSONB NOT NULL CHECK (jsonb_typeof(state)='object'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS public.metadata_connection_catalogues (
    source_connection_id UUID NOT NULL REFERENCES public.metadata_source_connections(source_connection_id),
    catalogue_id TEXT NOT NULL REFERENCES public.capability_catalogues(catalogue_id),
    status TEXT NOT NULL CHECK (status IN ('ACTIVE','INACTIVE')),
    activated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(source_connection_id,catalogue_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_connection_one_active_catalogue_v6
    ON public.metadata_connection_catalogues(source_connection_id) WHERE status='ACTIVE';
CREATE INDEX IF NOT EXISTS idx_connection_catalogue_lookup_v6
    ON public.metadata_connection_catalogues(catalogue_id,source_connection_id);
COMMIT;
