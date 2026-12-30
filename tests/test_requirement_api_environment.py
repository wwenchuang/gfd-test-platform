"""The execution gate must still work if the operator also owns production."""
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock
import json

import pytest

from task_server.api_testing import access, db
from task_server.api_testing.services import execution_service as service
from task_server.services import requirement_api_command as api

BASE = "https://qa-print.wisebeginner3d.com/app"


@pytest.mark.parametrize("prior", [
    {"selection": {"test_environment": "production"}},
    {"test_environment": "production"},
    {"test_plan": {"text": "请在正式环境验证"}},
    {"selection": {"test_environment": "staging"}},
    {"selection": "qa"},
])
def test_standalone_production_request_cannot_use_qa_assets(monkeypatch, prior):
    monkeypatch.setattr(db, "_session_factory", lambda: pytest.fail("must stop before opening API store"))
    row = {"result": json.dumps(prior)}
    result = api.advance(row, {}, {"api_test": {"base_url": BASE}}, story_reader=None)
    assert result["status"] == "api_scope_unconfigured"
    assert result["reason"] == "test_environment_mismatch"


@pytest.mark.parametrize("url", [
    "https://print.wisebeginner3d.com/app", "https://qa-prod.example.com/",
    "https://api.example.com/qa", "https://qa.example.com@prod.example.com",
    "http://qa-print.example.com", "https://api.example.com?qa=true",
])
def test_name_alone_cannot_establish_qa(url):
    from task_server.services.requirement_api_environment import EnvironmentMismatch, verify_base
    with pytest.raises(EnvironmentMismatch):
        verify_base(url, url)


def test_exact_qa_url_required():
    from task_server.services.requirement_api_environment import EnvironmentMismatch, verify_base
    verify_base(BASE + "/", BASE)
    with pytest.raises(EnvironmentMismatch):
        verify_base(BASE, "https://qa-other.example.com")


@pytest.mark.parametrize("kind", ["debug", "joint", "legacy_debug"])
@pytest.mark.parametrize("fault", ["production", "unknown", "superseded", "unverified_host", "ok"])
def test_worker_rechecks_requirement_before_first_request(monkeypatch, kind, fault):
    run = NS(id="item", created_by="owner", project_id="app", environment_revision_id="current",
             execution_type="debug" if kind != "joint" else "baseline_regression", cancellation_requested_at=None,
             idempotency_key="requirement-api-old" if kind == "legacy_debug" else "rerun",
             request_snapshot={"task": {"type": "requirement_joint"}} if kind == "joint" else
                              {"requirement_qa": True} if kind == "debug" else {})
    repo = Mock()
    repo.get_execution.return_value = run
    repo.compare_and_set_execution.return_value = False  # no actual dispatch
    repo.get_environment_revision.return_value = NS(id="current", environment_id="test", name="测试环境")
    repo.get_environment.return_value = NS(id="test", project_id="app", status="active",
        name="未指定" if fault == "unknown" else "QA", active_revision_id="stale" if fault == "superseded" else "current")
    monkeypatch.setattr(service, "ExecutionRepository", lambda session: repo)
    monkeypatch.setattr(access, "require_resource", Mock())
    monkeypatch.setattr(access, "require_execution_environment", Mock())
    monkeypatch.setattr(access, "environment_is_production", lambda *_: fault == "production")
    runtime = NS(base_url_for=lambda name: "https://print.wisebeginner3d.com" if fault == "unverified_host" else BASE)
    monkeypatch.setattr(service.EnvironmentService, "resolve_runtime", Mock(return_value=runtime))
    service.ExecutionService(MagicMock()).run("item")
    assert repo.request_cancellation.called == (fault != "ok")
    assert repo.compare_and_set_execution.called == (fault == "ok")


@pytest.mark.parametrize("kind", ["scheduled_job", "online_debug"])
def test_regular_api_requests_keep_their_existing_permission_check(monkeypatch, kind):
    run = NS(id="item", created_by="owner", project_id="app", environment_revision_id="current",
             execution_type="debug" if kind == "online_debug" else "scheduled", cancellation_requested_at=None,
             idempotency_key="regular", request_snapshot={"task": {"type": kind}})
    repo = Mock()
    repo.get_execution.return_value = run
    repo.compare_and_set_execution.return_value = False
    monkeypatch.setattr(service, "ExecutionRepository", lambda session: repo)
    monkeypatch.setattr(access, "require_resource", Mock())
    acl = Mock()
    monkeypatch.setattr(access, "require_execution_environment", acl)
    service.ExecutionService(MagicMock()).run("item")
    acl.assert_called_once()
    repo.compare_and_set_execution.assert_called_once()
    repo.request_cancellation.assert_not_called()


def test_debug_rerun_cannot_drop_requirement_guard_with_new_key(monkeypatch):
    repo = Mock()
    repo.get_execution.return_value = NS(project_id="app", source_revision_id="source",
        environment_revision_id="current", execution_type="debug", idempotency_key="requirement-api-old",
        request_snapshot={"request": {"case_version_ids": ["a"]}})
    monkeypatch.setattr(service, "ExecutionRepository", lambda session: repo)
    monkeypatch.setattr(access, "require_resource", Mock())
    executor = service.ExecutionService(MagicMock())
    executor.submit = Mock()
    executor.rerun("item", "actor", "different", ["a"])
    assert executor.submit.call_args.kwargs["requirement_qa"] is True


def test_resumed_standalone_keeps_old_command_fingerprint(monkeypatch):
    # A command may have been enqueued before an upgrade and still await its receipt.
    request = dict(project_id='p', source_revision_id='s', environment_revision_id='e',
                   case_version_ids=['v'], execution_type='debug', overrides={})
    repo = Mock()
    old = NS(id='old', idempotency_key='requirement-api-original', created_by='owner', execution_type='debug',
             request_snapshot={'fingerprint':service._fingerprint(request)})
    repo.get_by_idempotency.return_value = old
    monkeypatch.setattr(service, 'ExecutionRepository', lambda session: repo)
    monkeypatch.setattr(access, 'require_resource', Mock())
    monkeypatch.setattr(access, 'require_execution_environment', Mock())
    monkeypatch.setattr(access, 'get_access_profile', lambda _: {})
    executor = service.ExecutionService(MagicMock())
    executor._repository_view = Mock(return_value='old')
    assert executor.submit(request, 'owner', old.idempotency_key, requirement_qa=True) == 'old'
    with pytest.raises(service.ExecutionConflictError):
        executor.submit(dict(request, case_version_ids=['other']), 'owner', old.idempotency_key, requirement_qa=True)
    repo.create_execution.assert_not_called()
