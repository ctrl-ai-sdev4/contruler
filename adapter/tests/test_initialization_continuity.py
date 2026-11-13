"""An initial preparation failure is distinct from a lost/closed session."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hermes_plugin'))
intake = importlib.import_module('ctrlai_adapter.pre_intake')


@pytest.mark.parametrize('code', ['CATALOGUE_UNAVAILABLE', 'METADATA_WAIT_TIMEOUT',
                                 'PROFILE_SERVER_UNAVAILABLE', 'STATE_SNAPSHOT_UNSUPPORTED'])
def test_preparation_and_version_failures_do_not_erase_or_poison_binding(code):
    bindings = intake.SessionBindings()
    bindings.bind('session', 'original-epoch')
    record = SimpleNamespace(status='FAILED', failure_code=code, receipt_epoch='original-epoch',
                             outcome=intake.OUTCOME_EVALUATION_FAILED, evaluation_id='fixture')
    result = intake._apply_continuity(bindings, 'session', 'original-epoch', record,
                                      intake.OUTCOME_EVALUATION_FAILED)
    assert result == intake.OUTCOME_EVALUATION_FAILED
    assert bindings.lookup('session') == ('original-epoch', None)


@pytest.mark.parametrize('code', ['SESSION_STATE_MISSING', 'SESSION_STATE_INCONSISTENT', 'SESSION_CLOSED'])
def test_explicit_session_loss_is_permanent_and_never_rebinds(code):
    bindings = intake.SessionBindings()
    bindings.bind('session', 'original-epoch')
    record = SimpleNamespace(status='FAILED', failure_code=code, receipt_epoch='new-epoch',
                             outcome=intake.OUTCOME_EVALUATION_FAILED, evaluation_id='fixture')
    assert intake._apply_continuity(bindings, 'session', 'original-epoch', record,
                                    intake.OUTCOME_EVALUATION_FAILED) == intake.OUTCOME_CONTINUITY_LOST
    assert bindings.lookup('session') == ('original-epoch', code)
