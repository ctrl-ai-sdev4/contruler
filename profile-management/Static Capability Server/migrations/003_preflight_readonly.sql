-- Read-only inventory for the real database before migration review.
SELECT table_name, column_name, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name IN
 ('metadata_snapshots','capability_catalogues','static_capability_profiles')
ORDER BY table_name, ordinal_position;
SELECT conrelid::regclass AS table_name, conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint WHERE connamespace = 'public'::regnamespace
AND conrelid IN (to_regclass('public.metadata_snapshots'),
 to_regclass('public.capability_catalogues'),to_regclass('public.static_capability_profiles'))
ORDER BY table_name, conname;
SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'
AND tablename IN ('metadata_snapshots','capability_catalogues','static_capability_profiles')
ORDER BY tablename, indexname;
