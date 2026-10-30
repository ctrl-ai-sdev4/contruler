-- Review before applying. No DROP, DELETE, table reset, or runtime DDL.
-- Transactional, additive migration for existing MCP profiles and manually
-- created v0.3 tables. Legacy snapshot/catalogue bindings remain nullable.
BEGIN;
SELECT pg_advisory_xact_lock(hashtextextended('static-capability-migration-v3', 0));

CREATE TABLE IF NOT EXISTS public.metadata_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    tool_origin TEXT NOT NULL,
    mcp_server_id TEXT,
    mcp_server_version TEXT,
    agent_id TEXT,
    agent_version TEXT,
    metadata_hash TEXT NOT NULL,
    raw_metadata JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE public.metadata_snapshots ADD COLUMN IF NOT EXISTS normalized_metadata JSONB;
-- Existing snapshots remain untouched and cannot be activated by the new importer
-- without their complete normalized inputs.
CREATE TABLE IF NOT EXISTS public.capability_catalogues (
    catalogue_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES public.metadata_snapshots(snapshot_id),
    tool_origin TEXT NOT NULL,
    metadata_hash TEXT NOT NULL,
    classifier_name TEXT NOT NULL,
    classifier_version TEXT NOT NULL,
    profile_schema_version TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    activated_at TIMESTAMPTZ
);
ALTER TABLE public.capability_catalogues ADD COLUMN IF NOT EXISTS catalogue_version TEXT;
ALTER TABLE public.capability_catalogues ADD COLUMN IF NOT EXISTS source_key TEXT;
ALTER TABLE public.capability_catalogues ADD COLUMN IF NOT EXISTS tool_count INTEGER;
ALTER TABLE public.capability_catalogues ADD COLUMN IF NOT EXISTS profile_count INTEGER;

ALTER TABLE public.static_capability_profiles ALTER COLUMN mcp_server_id DROP NOT NULL;
ALTER TABLE public.static_capability_profiles ADD COLUMN IF NOT EXISTS tool_origin TEXT NOT NULL DEFAULT 'MCP';
UPDATE public.static_capability_profiles SET tool_origin = 'MCP' WHERE tool_origin IS NULL AND mcp_server_id IS NOT NULL;
ALTER TABLE public.static_capability_profiles ALTER COLUMN tool_origin SET DEFAULT 'MCP';
ALTER TABLE public.static_capability_profiles ALTER COLUMN tool_origin SET NOT NULL;
ALTER TABLE public.static_capability_profiles ADD COLUMN IF NOT EXISTS agent_id TEXT;
ALTER TABLE public.static_capability_profiles ADD COLUMN IF NOT EXISTS agent_version TEXT;
ALTER TABLE public.static_capability_profiles ADD COLUMN IF NOT EXISTS snapshot_id TEXT;
ALTER TABLE public.static_capability_profiles ADD COLUMN IF NOT EXISTS catalogue_id TEXT;

-- Keep old manually created catalogues unchanged; new records require all
-- binding fields. NOT VALID preserves pre-existing rows, enforcing new writes.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'catalogue_active_complete_v3' AND conrelid = 'public.capability_catalogues'::regclass) THEN
        ALTER TABLE public.capability_catalogues ADD CONSTRAINT catalogue_active_complete_v3 CHECK (
            status <> 'ACTIVE' OR (catalogue_version IS NOT NULL AND source_key IS NOT NULL
                AND tool_count IS NOT NULL AND profile_count IS NOT NULL AND tool_count > 0 AND profile_count = tool_count)
        ) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scp_origin_identity_v3' AND conrelid = 'public.static_capability_profiles'::regclass) THEN
        ALTER TABLE public.static_capability_profiles ADD CONSTRAINT scp_origin_identity_v3 CHECK (
            (tool_origin = 'MCP' AND mcp_server_id IS NOT NULL AND agent_id IS NULL AND agent_version IS NULL)
            OR (tool_origin = 'HERMES_BUILTIN' AND mcp_server_id IS NULL AND mcp_server_version IS NULL AND agent_id IS NOT NULL AND agent_version IS NOT NULL)
        ) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scp_binding_pair_v3' AND conrelid = 'public.static_capability_profiles'::regclass) THEN
        ALTER TABLE public.static_capability_profiles ADD CONSTRAINT scp_binding_pair_v3 CHECK (
            (catalogue_id IS NULL AND snapshot_id IS NULL) OR (catalogue_id IS NOT NULL AND snapshot_id IS NOT NULL)
        ) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'snapshot_identity_v3' AND conrelid = 'public.metadata_snapshots'::regclass) THEN
        ALTER TABLE public.metadata_snapshots ADD CONSTRAINT snapshot_identity_v3 CHECK (
            (tool_origin = 'MCP' AND mcp_server_id IS NOT NULL AND agent_id IS NULL AND agent_version IS NULL)
            OR (tool_origin = 'HERMES_BUILTIN' AND mcp_server_id IS NULL AND mcp_server_version IS NULL AND agent_id IS NOT NULL AND agent_version IS NOT NULL)
        ) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scp_snapshot_fk_v3' AND conrelid = 'public.static_capability_profiles'::regclass) THEN
        ALTER TABLE public.static_capability_profiles ADD CONSTRAINT scp_snapshot_fk_v3 FOREIGN KEY(snapshot_id) REFERENCES public.metadata_snapshots(snapshot_id) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'scp_catalogue_fk_v3' AND conrelid = 'public.static_capability_profiles'::regclass) THEN
        ALTER TABLE public.static_capability_profiles ADD CONSTRAINT scp_catalogue_fk_v3 FOREIGN KEY(catalogue_id) REFERENCES public.capability_catalogues(catalogue_id) NOT VALID;
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_static_capability_origin_mcp ON public.static_capability_profiles(tool_origin, mcp_server_id, tool_name);
CREATE INDEX IF NOT EXISTS idx_static_capability_origin_agent ON public.static_capability_profiles(tool_origin, agent_id, tool_name);
CREATE INDEX IF NOT EXISTS idx_static_capability_catalogue ON public.static_capability_profiles(catalogue_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_catalogue_tool_unique_v3 ON public.static_capability_profiles(catalogue_id, tool_origin, COALESCE(mcp_server_id, agent_id), tool_name) WHERE catalogue_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_catalogue_active_source_v3 ON public.capability_catalogues(source_key) WHERE status = 'ACTIVE' AND source_key IS NOT NULL;
-- Catalogue IDs are content-derived idempotency keys. Source-level advisory
-- locks serialize ACTIVE replacement across server/import processes.
COMMIT;
