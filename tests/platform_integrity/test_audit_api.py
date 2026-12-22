"""Offline regression probes for the requirement API receipt, with no DB or service calls.

Point PYTHONPATH at the checkout under review. Use pytest -p no:cacheprovider.
"""
from datetime import datetime, timezone
import json
from types import MappingProxyType
from unittest.mock import Mock
from uuid import UUID

import pytest

from task_server.api_testing import db, http
from task_server.api_testing.services import execution_service
from task_server.api_testing.services.execution_service import ExecutionView
from task_server.services import requirement_api_command


def uid(i):
    return str(UUID(int=i))


PROJECT, SOURCE, ENV, RUN = (uid(i) for i in range(1, 5))
A, B, OTHER = '/points/balance', '/points/flows/page', '/unrelated'
PATHS = {A: 'balance', B: 'ledger'}
ENDPOINTS = {A: uid(10), B: uid(11)}
STAMP = datetime(2026, 12, 14, tzinfo=timezone.utc)


def case(path, slot, *, status='PASSED', endpoint=None):
    return MappingProxyType(dict(
        case_name='probe-' + str(slot), method='GET', path=path, status=status,
        execution_case_id=uid(20 + slot), case_version_id=uid(30 + slot),
        execution_role='requested', endpoint_id=endpoint or ENDPOINTS.get(path, uid(99)),
    ))


@pytest.fixture
def read_receipt(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Receipt lookup must not request a DB, dispatch work or refresh materials')

    monkeypatch.setattr(db, '_session_factory', lambda: forbidden)
    monkeypatch.setattr(http, '_enqueue_execution', forbidden)
    monkeypatch.setattr(http, '_enqueue_thinking_ai_job', forbidden)
    service = Mock(spec=execution_service.ExecutionService)
    service.submit.side_effect = forbidden
    monkeypatch.setattr(execution_service, 'ExecutionService', lambda factory: service)

    def read(*rows, **overrides):
        fields = dict(
            id=RUN, project_id=PROJECT, source_revision_id=SOURCE, environment_revision_id=ENV,
            task_id=None, task_name=None, task_type=None, execution_source='online_debug',
            execution_type='debug', execution_trigger='', state='DONE', environment_name='测试环境',
            application_name='demo', business_name='points', cancellation_requested=False,
            created_at=STAMP, started_at=STAMP, finished_at=STAMP,
            case_statuses=tuple(c['status'] for c in rows), case_results=tuple(rows),
            summary=MappingProxyType(dict(total=len(rows), passed=sum(c['status'] == 'PASSED' for c in rows))),
            notifications=MappingProxyType({}),
        )
        service.get.return_value = ExecutionView(**{**fields, **overrides})
        receipt = dict(api_execution_id=RUN, api_case_count=2,
                       api_scope=[PROJECT, SOURCE, ENV, ENDPOINTS])
        result = requirement_api_command.advance(
            {'result': json.dumps(receipt), 'story': '12345'},
            {'username': 'offline-qa'}, {'api_test': {'paths': PATHS}}, story_reader=forbidden,
        )
        service.get.assert_called_once_with(RUN, include_evidence=False)
        return result['status']

    return read


def test_complete_reordered_set_passes(read_receipt):
    assert read_receipt(case(B, 1), case(A, 0)) == 'api_passed'


def test_in_flight_is_not_terminal(read_receipt):
    assert read_receipt(case(A, 0), state='RUNNING', finished_at=None) == 'api_executing'


@pytest.mark.parametrize('rows, metadata', [
    pytest.param((case(A, 0),), {}, id='missing-row'),
    pytest.param((case(A, 0), case(B, 1, status='FAILED')), {}, id='failed-assertion'),
    pytest.param((case(A, 0), case(A, 1)), {}, id='duplicate-path-missing-second'),
    pytest.param((case(A, 0), case(OTHER, 1, endpoint=ENDPOINTS[B])), {}, id='unplanned-path'),
    pytest.param((case(A, 0), case(B, 1, endpoint=uid(99))), {}, id='wrong-endpoint-id'),
    pytest.param((case(A, 0), case(B, 1)), {'state': 'CANCELLED', 'cancellation_requested': True},
                 id='cancelled-despite-passed-cases'),
    pytest.param((case(A, 0), case(B, 1)), {'id': uid(77)}, id='wrong-run'),
    pytest.param((case(A, 0), case(B, 1)), {'project_id': uid(77)}, id='wrong-project'),
    pytest.param((case(A, 0), case(B, 1)), {'source_revision_id': uid(77)}, id='wrong-source'),
    pytest.param((case(A, 0), case(B, 1)), {'environment_revision_id': uid(77)}, id='wrong-environment'),
])
def test_bad_receipts_never_sign_off(read_receipt, rows, metadata):
    assert read_receipt(*rows, **metadata) != 'api_passed'
