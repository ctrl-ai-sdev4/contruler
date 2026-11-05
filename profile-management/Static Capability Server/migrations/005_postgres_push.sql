-- Push protocol state is committed with Snapshot/Catalogue/Profile writes.
-- No existing data is removed. Runtime does not run migrations.
BEGIN;
CREATE TABLE IF NOT EXISTS public.metadata_push_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    state jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO public.metadata_push_state(singleton, state)
VALUES (true, '{"format_version":1,"events":{},"sources":{},"snapshots":{}}'::jsonb)
ON CONFLICT (singleton) DO NOTHING;
COMMIT;
