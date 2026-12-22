"""Only a failed design may publish a bounded machine code to the version card."""
import json

import pytest

from task_server.services import feishu_development_design as generation, my_test_versions as cards
from test_review_design_materials import version


@pytest.fixture
def generate(monkeypatch, tmp_path):
    cfg = dict(user_id='user', username='qa')
    event = dict(acceptance_criteria=['打开奖励页面'])
    monkeypatch.setattr(generation.requirement_design, '_root', lambda: tmp_path)
    monkeypatch.setattr(generation, 'store_source', lambda *args, **kwargs: 'source')

    def run(error, *, status='failed', refresh=False, embedded=False):
        monkeypatch.setattr(generation.requirement_design, 'start',
                            lambda *a, **kw: dict(status=status, error=error, id='run', result={}))
        if refresh:
            return generation.create_refresh_design(cfg, event, [], 'refresh')
        return generation.create_design(dict(cfg, prd_images=embedded), event, None)
    return run


@pytest.mark.parametrize('reason', [
    'invalid_sources', 'incomplete_prd_inventory', 'invalid_prd_inventory_source',
    'prd_inventory_invalid_v10', 'prd_inventory_missing_p100', 'model_timeout',
    'model_request_failed', 'invalid_model_response', 'invalid_item', 'invalid_steps',
    'empty_design', 'incomplete_prd_cases', 'response_too_large', 'prd_audit_incomplete',
])
def test_whitelisted_failure_includes_only_code_and_existing_ids(generate, reason):
    receipt = dict(status='design_failed', reason=reason, source_id='source', design_id='run')
    for refresh in [True, False]:
        assert generate('生成失败（'+reason+'）', refresh=refresh) == receipt


@pytest.mark.parametrize('value', [
    None, [], {}, 'private', '生成失败（secret_token）', '生成失败（model_timeout） private',
    '生成失败（prd_inventory_invalid_v1234567）', '生成失败（prd_inventory_invalid_h5）',
    '生成失败（prd_inventory_missing_p0）', '生成失败（prd_inventory_missing_p01）',
    '生成失败（prd_inventory_missing_p9_extra）', '生成失败（model_timeout）\n',
])
def test_unknown_failure_never_displays_upstream_text(generate, value):
    assert generate(value) == dict(status='design_failed', source_id='source', design_id='run')


def test_success_and_running_never_inherit_past_error_and_audit_still_blocks(generate):
    for status in ('running','completed'):
        assert 'reason' not in generate('生成失败（model_timeout）',status=status)
    assert generate(None, status='completed', embedded=True)['reason'] == 'prd_audit_incomplete'


@pytest.mark.parametrize('reason', ['invalid_sources','prd_inventory_missing_p2','prd_audit_incomplete'])
def test_version_card_receives_current_failure_before_any_sync(version, monkeypatch, reason):
    run, old, _, _, calls, *_ = version
    old.update(reason='model_timeout', status='design_failed')
    result = dict(status='design_failed', reason=reason, source_id='source', design_id='run')
    monkeypatch.setattr(generation, 'create_design', lambda *args: result)
    failed = run()
    assert cards.summarize_command(failed)['reason'] == reason
    assert failed['status'] == 'design_failed' and not calls
    result.update(status='design_running')
    assert 'reason' not in cards.summarize_command(run())
    assert not calls


def test_version_command_does_not_forward_untrusted_reason(version, monkeypatch):
    monkeypatch.setattr(generation, 'create_design',
                        lambda *args: dict(status='design_failed', reason='private error', source_id='source'))
    receipt = version[0]()
    assert 'private' not in json.dumps(receipt)
    assert 'reason' not in cards.summarize_command(receipt)
