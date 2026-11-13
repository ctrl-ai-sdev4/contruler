-- Preserve Migration 001 and all existing payloads/epochs/history.
ALTER TABLE ctrlai_runtime.runtime_sessions
    ADD COLUMN lifecycle text NOT NULL DEFAULT 'INITIALIZING',
    ADD COLUMN initialized_at timestamptz,
    ADD COLUMN closed_at timestamptz;

-- Only positively pristine rows become INITIALIZING. Contradictory rows are
-- marked ACTIVE (missing state), never silently reset to a new trajectory.
UPDATE ctrlai_runtime.runtime_sessions s
SET lifecycle = CASE WHEN s.payload IS NULL AND s.state_version = 0
    AND NOT EXISTS (SELECT 1 FROM ctrlai_runtime.runtime_evaluations e
        WHERE e.session_key=s.session_key AND e.status IN ('PEI_READY','RESULT_RECORDED'))
    AND NOT EXISTS (SELECT 1 FROM ctrlai_runtime.runtime_call_history h WHERE h.session_key=s.session_key)
    AND NOT EXISTS (SELECT 1 FROM ctrlai_runtime.runtime_decisions d
        WHERE d.session_key=s.session_key AND d.pd_outcome IS NOT NULL)
    THEN 'INITIALIZING' ELSE 'ACTIVE' END;
UPDATE ctrlai_runtime.runtime_sessions SET initialized_at=updated_at WHERE lifecycle='ACTIVE';

ALTER TABLE ctrlai_runtime.runtime_sessions
    ADD CONSTRAINT runtime_session_lifecycle CHECK (lifecycle IN ('INITIALIZING','ACTIVE','CLOSED')),
    ADD CONSTRAINT runtime_session_initial CHECK (lifecycle <> 'INITIALIZING'
        OR (payload IS NULL AND state_version=0 AND initialized_at IS NULL)),
    ADD CONSTRAINT runtime_session_activated CHECK (lifecycle <> 'ACTIVE' OR initialized_at IS NOT NULL),
    ADD CONSTRAINT runtime_session_closed CHECK ((lifecycle='CLOSED')=(closed_at IS NOT NULL));

ALTER TABLE ctrlai_runtime.runtime_evaluations
    ADD COLUMN supply_deadline_at timestamptz,
    ADD COLUMN supply_next_attempt_at timestamptz,
    ADD COLUMN supply_wait_attempts integer NOT NULL DEFAULT 0 CHECK (supply_wait_attempts >= 0);
