"""Wire the opt-in durable backend without changing memory-mode contracts."""
from .catalogue_supply import CatalogueSupplier
from .postgres_db import DBSettings, RuntimeDB
from .postgres_store import PostgresEvaluationStore
from .postgres_engine import PostgresEvaluationEngine
from .postgres_decisions import PostgresControlCoordinator
from .postgres_jobs import DurableSupplier


def configure(environ, store, engine, supplier, control):
    mode = (environ.get('ARSF_STATE_BACKEND') or 'memory').strip().lower()
    if mode == 'memory':
        return store, engine, supplier, control, None
    if mode != 'postgres':
        raise ValueError('ARSF_STATE_BACKEND must be memory or postgres')
    if not isinstance(supplier, CatalogueSupplier):
        raise ValueError('PostgreSQL Runtime requires catalogue-1.1 supply mode')
    db = RuntimeDB(DBSettings.from_environment(environ),
                   schema=environ.get('ARSF_DB_SCHEMA') or 'ctrlai_runtime')
    db.check()  # Never apply a migration implicitly when starting a server.
    store = PostgresEvaluationStore(db, max_evaluations=store.max_evaluations,
                                    max_request_bytes=store.max_request_bytes,
                                    metadata_wait_seconds=float(environ.get('ARSF_METADATA_WAIT_SECONDS', '15')),
                                    metadata_retry_seconds=float(environ.get('ARSF_METADATA_RETRY_SECONDS', '1')),
                                    metadata_max_attempts=int(environ.get('ARSF_METADATA_MAX_ATTEMPTS', '16')))
    from .content_key import keyring_from_environment
    # Read only when the channel is on; a malformed key ring stops the start (ValueError).
    content_keys = keyring_from_environment(environ) if engine.content_evidence else None
    engine = PostgresEvaluationEngine(db, boundary=engine.boundary, content_keys=content_keys,
                                      max_sessions=engine.max_sessions,
                                      max_session_calls=engine.max_session_calls,
                                      cbase_configured=engine.cbase_configured,
                                      content_evidence=engine.content_evidence,
                                      multi_source=engine.multi_source,
                                      trusted_sensitivity=engine.trusted_sensitivity)
    control = PostgresControlCoordinator(db, control)
    supplier = DurableSupplier(db, supplier, store, engine)
    return store, engine, supplier, control, db
