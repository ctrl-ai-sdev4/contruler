-- Read-only verification after 006. No data or ownership is modified.
SELECT current_database() AS database_name;
SELECT table_name FROM information_schema.tables
WHERE table_schema='public' AND table_name IN
('metadata_source_connections','metadata_push_state_v2','metadata_connection_catalogues')
ORDER BY table_name;
SELECT indexname,indexdef FROM pg_indexes
WHERE schemaname='public' AND indexname='idx_connection_one_active_catalogue_v6';
SELECT count(*) AS connections FROM public.metadata_source_connections;
SELECT count(*) AS connection_states FROM public.metadata_push_state_v2;
SELECT count(*) AS connection_catalogues FROM public.metadata_connection_catalogues;
SELECT source_connection_id,count(*) AS active_count
FROM public.metadata_connection_catalogues WHERE status='ACTIVE'
GROUP BY source_connection_id HAVING count(*) > 1;
