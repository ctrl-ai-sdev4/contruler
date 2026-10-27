-- Read-only checks after the operator has applied migrations 003 and 004.
SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns WHERE table_schema='public'
AND ((table_name='metadata_snapshots' AND column_name IN
 ('normalized_metadata','normalizer_version','snapshot_schema_version'))
OR (table_name='capability_catalogues' AND column_name='catalogue_version'))
ORDER BY table_name,column_name;
SELECT profile_schema_version, (catalogue_id IS NULL) AS legacy_unbound, count(*)
FROM public.static_capability_profiles GROUP BY 1,2 ORDER BY 1,2;
SELECT catalogue_id,profile_schema_version,status,metadata_hash
FROM public.capability_catalogues ORDER BY created_at DESC;
