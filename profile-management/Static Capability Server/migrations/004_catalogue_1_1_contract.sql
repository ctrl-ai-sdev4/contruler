-- Catalogue/Profile Schema 1.1 contract. Run 003 first if its catalogue
-- columns/indexes have not been applied. No historical row is rewritten.
BEGIN;
SELECT pg_advisory_xact_lock(hashtextextended('static-capability-migration-v4', 0));
ALTER TABLE public.metadata_snapshots ADD COLUMN IF NOT EXISTS normalized_metadata JSONB;
ALTER TABLE public.metadata_snapshots ADD COLUMN IF NOT EXISTS normalizer_version TEXT;
ALTER TABLE public.metadata_snapshots ADD COLUMN IF NOT EXISTS snapshot_schema_version TEXT;
ALTER TABLE public.capability_catalogues ADD COLUMN IF NOT EXISTS catalogue_version TEXT;
-- All new 1.1 inputs are validated by the application before activation.
-- Columns deliberately remain nullable for old snapshots and Legacy 1.0 rows.
COMMIT;
