"""Explicit lifecycle; absence of a payload is not proof of a new session."""
from .state_codec import SnapshotError


class SessionStateError(SnapshotError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def validate_initializing(db, row, conn):
    if (row['lifecycle'] != 'INITIALIZING' or row['payload'] is not None
            or row['state_version'] != 0 or row['initialized_at'] is not None):
        raise SessionStateError('SESSION_STATE_INCONSISTENT')
    key = row['session_key']
    # A failed control response without a PD outcome is NOT past execution.
    contradicted = conn.execute(
        f'SELECT EXISTS (SELECT 1 FROM {db.table("runtime_call_history")} WHERE session_key=%s) '
        f'OR EXISTS (SELECT 1 FROM {db.table("runtime_evaluations")} WHERE session_key=%s '
        "AND status IN ('PEI_READY','RESULT_RECORDED')) "
        f'OR EXISTS (SELECT 1 FROM {db.table("runtime_decisions")} WHERE session_key=%s '
        'AND pd_outcome IS NOT NULL)', (key, key, key)).fetchone()[0]
    if contradicted:
        raise SessionStateError('SESSION_STATE_INCONSISTENT')
