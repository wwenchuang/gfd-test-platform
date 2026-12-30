"""Validate a trusted user selection, then freeze one UI execution batch."""

import hashlib
import json
import re

from . import business_line_service, case_service
from .operation_attribution import current_actor
from .ui_case_platforms import platform_binding
from .ui_case_compiler import compile_ui_case
from .ui_execution_contract import AccessDenied, require_ui_actor, resolve_ui_target
from .ui_execution_store import BatchConflict, UiExecutionStore, default_db_path


_REVISION = re.compile(r"^[0-9a-f]{64}$")
_REFERENCE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_REQUEST_KEYS = {"app_id", "cases", "targets", "suite_id", "suite_revision", "test_data_refs", "notifications", "release_report", "expected_build", "runtime_environment"}


class BatchValidationError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _identifier(value, code):
    if not isinstance(value, str) or not _REFERENCE.fullmatch(value):
        raise BatchValidationError(code)
    return value


def _normalize_request(request):
    if not isinstance(request, dict) or set(request) - _REQUEST_KEYS:
        raise BatchValidationError("request_invalid")
    app_id = _identifier(request.get("app_id"), "app_required")
    cases = request.get("cases")
    targets = request.get("targets")
    if not isinstance(cases, list) or not 1 <= len(cases) <= 200:
        raise BatchValidationError("cases_invalid")
    if not isinstance(targets, list) or not 1 <= len(targets) <= 8 or len(cases) * len(targets) > 400:
        raise BatchValidationError("targets_invalid")
    normalized_cases, seen = [], set()
    for item in cases:
        if not isinstance(item, dict) or set(item) != {"case_id", "revision"}:
            raise BatchValidationError("case_invalid")
        case_id = _identifier(item["case_id"], "case_invalid")
        revision = item["revision"]
        if not isinstance(revision, str) or not _REVISION.fullmatch(revision) or case_id in seen:
            raise BatchValidationError("case_invalid")
        seen.add(case_id)
        normalized_cases.append({"case_id": case_id, "revision": revision})
    normalized_targets, seen = [], set()
    for item in targets:
        if not isinstance(item, dict) or set(item) != {"runner_id", "device_id", "platform"}:
            raise BatchValidationError("target_invalid")
        target = {key: _identifier(item[key], "target_invalid") for key in ("runner_id", "device_id", "platform")}
        if target["platform"] not in {"android", "ios"}:
            raise BatchValidationError("target_invalid")
        key = tuple(target.values())
        if key in seen:
            raise BatchValidationError("target_duplicate")
        seen.add(key)
        normalized_targets.append(target)
    references = request.get("test_data_refs", [])
    if not isinstance(references, list) or len(references) > 32:
        raise BatchValidationError("test_data_refs_invalid")
    references = [_identifier(value, "test_data_refs_invalid") for value in references]
    if len(set(references)) != len(references):
        raise BatchValidationError("test_data_refs_invalid")
    notifications = request.get("notifications", {"enabled": False})
    if not isinstance(notifications, dict) or set(notifications) != {"enabled"} or type(notifications.get("enabled")) is not bool:
        raise BatchValidationError("notifications_invalid")
    release_report = request.get("release_report", {"enabled": False})
    if not isinstance(release_report, dict) or set(release_report) != {"enabled"} or type(release_report.get("enabled")) is not bool:
        raise BatchValidationError("release_report_invalid")
    if notifications["enabled"] and not release_report["enabled"]:
        raise BatchValidationError("notifications_require_release_report")
    suite_id = request.get("suite_id")
    suite_revision = request.get("suite_revision")
    if (suite_id is None) != (suite_revision is None):
        raise BatchValidationError("suite_invalid")
    if suite_id is not None:
        suite_id = _identifier(suite_id, "suite_invalid")
        suite_revision = _identifier(suite_revision, "suite_invalid")
    build = request.get("expected_build")
    extra = {}
    if "expected_build" in request:
        keys = {"package", "version_name", "version_code", "environment", "build_id"}
        if not isinstance(build, dict) or set(build) != keys or build["environment"] not in ("qa", "installed"):
            raise BatchValidationError("expected_build_invalid")
        extra["expected_build"] = {k: _identifier(build[k], "expected_build_invalid") for k in keys}
    runtime = request.get('runtime_environment')
    if runtime is not None:
        tablet = app_id == 'com.kfb.model.hd' and runtime == 'qa' and build
        if not tablet and (app_id != 'com.kfb.model' or runtime not in ('qa','production','h5_pre')):
            raise BatchValidationError('app_environment_invalid')
        if build and build['environment']=='qa' and runtime!='qa':
            raise BatchValidationError('app_environment_conflict')
        extra['runtime_environment'] = runtime
    return {**extra, "app_id": app_id, "cases": normalized_cases, "targets": normalized_targets,
            "suite_id": suite_id, "suite_revision": suite_revision,
            "test_data_refs": references, "notifications": {"enabled": notifications["enabled"]},
            "release_report": {"enabled": release_report["enabled"]}}


def _request_hash(request):
    data = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _store():
    return UiExecutionStore()


def _require_ui_admission():
    from .ui_batch_dispatch import enabled
    if not enabled():
        raise BatchValidationError("feature_disabled")


def _authorize_notifications(actor, normalized):
    if normalized["notifications"]["enabled"]:
        require_ui_actor(actor, permission="platform.notify", app_id=normalized["app_id"])


def create_ui_batch(actor, request, idempotency_key):
    """Freeze selected shared baselines and dispatch intents without creating jobs."""
    _require_ui_admission()
    if not isinstance(request,dict):
        raise BatchValidationError('request_invalid')
    profile = require_ui_actor(actor, app_id=_identifier(request.get('app_id'),'app_required'))
    key = _identifier(idempotency_key, "idempotency_key_invalid")
    store = _store()
    prior = store.find_idempotent(profile["user_id"], key)
    if prior and 'release_report' not in request:
        # A pre-upgrade browser may retry an unknown submission. Validate every
        # old field, then compare its exact old normalized digest. This branch
        # reads a receipt only: it never creates intent or reauthorizes delivery.
        legacy = _normalize_request({**request,'release_report':{'enabled':True}})
        legacy.pop('release_report')
        if prior['request_hash'] == _request_hash(legacy):
            return get_ui_batch(actor,prior['ui_batch_id'])
    normalized = _normalize_request(request)
    request_hash = _request_hash(normalized)
    if prior:
        if prior["request_hash"] != request_hash:
            raise BatchConflict("idempotency_conflict")
        _authorize_notifications(actor,normalized)
        return get_ui_batch(actor,prior['ui_batch_id'])
    _authorize_notifications(actor,normalized)
    return store.create_batch(_prepare_ui_batch(actor, normalized, profile, key, request_hash))


def _prepare_ui_batch(actor, normalized, profile, key, request_hash):
    from .ui_batch_dispatch import requires_qa_readback
    if requires_qa_readback(key):
        if normalized.get('runtime_environment', 'qa') != 'qa':
            raise BatchValidationError('app_environment_conflict')
        if normalized['app_id'] != 'com.kfb.model':
            raise BatchValidationError('app_environment_invalid')
        normalized = dict(normalized, runtime_environment='qa', qa_environment_check_only=True)
    application = business_line_service.configured_test_application(normalized['app_id']) or {}
    resolved_targets = []
    for target in normalized["targets"]:
        resolved = resolve_ui_target(normalized["app_id"], target, actor)
        if not resolved["ok"]:
            raise BatchValidationError(resolved["block_code"])
        if build := normalized.get("expected_build"):
            versions = resolved["device_snapshot"].get("app_versions") or []
            if (resolved["target_package"] != build["package"] or len(versions) != 1
                    or versions[0].get("installed") is not True or versions[0].get("package") != build["package"]):
                raise BatchValidationError("app_version_changed")
            from .mobile_release_replay import admits_version_upgrade
            if (any(str(versions[0].get(k, "")) != build[k] for k in ("version_name", "version_code"))
                    and not admits_version_upgrade(profile["user_id"], normalized, target, resolved)):
                raise BatchValidationError("app_version_changed")
        resolved = dict(resolved)
        mapping = {"app_id": normalized["app_id"], "platform_mappings": resolved["platform_mappings"],
                   "target_package": resolved["target_package"]}
        resolved["mapping_revision"] = _request_hash(mapping)
        resolved_targets.append(resolved)
    # One catalog fetch for the selected scope; never trust a supplied path or _root.
    selected = {case["case_id"]: case for case in normalized["cases"]}
    catalog = {row.get("case_id"): row for row in case_service.list_task_case_assets()
               if row.get("case_id") in selected and not row.get("error")}
    from .requirement_scripts import active_assets
    generated = active_assets.get() or {}
    if normalized['app_id'] == 'com.kfb.model.hd' and normalized.get('runtime_environment'):
        if not all(generated.get(key, {}).get('qa_observe') is True for key in selected):
            raise BatchValidationError('app_environment_invalid')
    catalog.update(generated)
    snapshots, attempts = [], []
    for case in normalized["cases"]:
        asset = catalog.get(case["case_id"])
        if not asset or asset.get("app_package") != normalized["app_id"]:
            raise BatchValidationError("case_unavailable")
        try:
            source = asset['yaml_content'] if case['case_id'] in generated else case_service.task_case_yaml(asset)
        except (OSError, ValueError) as error:
            raise BatchValidationError("case_unavailable") from error
        if not isinstance(source, str) or hashlib.sha256(source.encode("utf-8")).hexdigest() != case["revision"]:
            raise BatchValidationError("case_revision_changed")
        metadata = {key: asset.get(key) for key in ("module", "file", "task_name", "app_package", "app_name", "platform", "business", "status", "goal", "expected")}
        if case['case_id'] in generated:
            metadata.update({k:asset[k] for k in ('generated_plan','source_id','design_case')})
            for field in ('h5_retest','release_scope','qa_observe','qa_account_mask'):
                if field in asset:
                    metadata[field] = asset[field]
        metadata['app_name'] = application.get('name') or asset.get('app_name') or '应用'
        snapshots.append({"case_id": case["case_id"], "case_revision": case["revision"],
                          "source_yaml": source, "source_hash": case["revision"], "metadata": metadata})
        platforms, _ = platform_binding(asset)
        for target, resolution in zip(normalized["targets"], resolved_targets):
            if resolution["platform"] not in platforms:
                raise BatchValidationError("case_platform_mismatch")
            from .ui_attempt_progress import stable_step_ids
            compiled = compile_ui_case({"yaml_content": source,
                "step_ids": stable_step_ids(case["case_id"], case["revision"], source)}, resolution)
            if not compiled["ok"]:
                raise BatchValidationError(compiled["block_code"])
            attempts.append({"case_id": case["case_id"], "case_revision": case["revision"],
                             "target": target, "target_resolution": resolution, "compiled_case": compiled})
    from .feishu_service import task_app_feishu_channel
    channel = task_app_feishu_channel(application)
    selection = {**normalized, "notifications": {**normalized["notifications"],
        "channel_id": channel["channel_id"], "target_label": channel["target_label"], "source": channel["source"]}}
    trusted = current_actor()
    prepared = {"owner_user_id": profile["user_id"], "owner_username": profile["username"],
                "owner_display_name": trusted["display_name"], "app_id": normalized["app_id"],
                "suite_id": normalized["suite_id"], "suite_revision": normalized["suite_revision"],
                "idempotency_key": key, "request_hash": request_hash, "selection": selection,
                "snapshots": snapshots, "attempts": attempts}
    return prepared


def get_ui_batch(actor, batch_id):
    profile = require_ui_actor(actor, permission="ui.view")
    if not isinstance(batch_id, str) or not re.fullmatch(r"uib_[0-9a-f]{32}", batch_id):
        return None
    if not default_db_path().exists():
        return None
    batch = _store().get_batch(batch_id)
    if not batch:
        return None
    if not profile.get("is_superuser") and batch["owner_user_id"] != profile["user_id"]:
        return None
    require_ui_actor(actor, permission="ui.view", app_id=batch["app_id"])
    return batch


def list_ui_batches(actor, filters=None, cursor="", limit=20):
    profile = require_ui_actor(actor, permission="ui.view")
    filters = filters or {}
    if not isinstance(filters, dict) or set(filters) - {"app_id", "scope"}:
        raise BatchValidationError("filters_invalid")
    scope = filters.get("scope", "own")
    if scope not in {"own", "all"}:
        raise BatchValidationError("scope_invalid")
    if scope == "all" and not profile.get("is_superuser"):
        raise AccessDenied("team_scope_forbidden")
    app_id = filters.get("app_id")
    if app_id:
        app_id = _identifier(app_id, "app_invalid")
        require_ui_actor(actor, permission="ui.view", app_id=app_id)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise BatchValidationError("limit_invalid")
    if not isinstance(cursor, str):
        raise BatchValidationError("cursor_invalid")
    # Ownership is admin-sensitive; app scope applies to every actor.
    allowed = (profile.get("scope") or {}).get("ui_apps")
    app_ids = None if allowed == "*" else tuple(allowed or [])
    if not default_db_path().exists():
        return {"items": [], "next_cursor": ""}
    return _store().list_batches(None if scope == "all" else profile["user_id"],
                                 app_id, cursor, limit, app_ids)


def append_case_attempt(batch_id, case_id, case_revision, target, compiled_case):
    """Internal T4 retry hook; case, target, and compilation must match a frozen attempt."""
    return _store().append_case_attempt(batch_id, case_id, case_revision, target, compiled_case)


def preflight_ui_batch(actor, request, *, idempotency_key='preflight'):
    from .ui_batch_dispatch import preflight_ui_batch as preflight
    return preflight(actor, request, idempotency_key=idempotency_key)
