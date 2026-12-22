"""Exercise the same notice ledger used by both real Runners."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from runner_mobile_overlay import execute
from scripts import mobile_android_overlay, mobile_ios_overlay


def test_verified_receipt_is_bound_to_notice_and_job(tmp_path, monkeypatch):
    spec = dict(message_id='om_ab',version='2.0.5',code='79',build='234',url='https://www.pgyer.com/example')
    job = dict(release_install=spec,ui_execution_contract='ui-v1',ui_claim_token='claim',ui_batch_id='uib_1',
               app_id='com.kfb.model',runtime_environment='qa',platform='ios',target_runner_id='r',
               device_id='d',target_package='com.kfb.3d',job_id='uib_1_1_1')
    runner = SimpleNamespace(RUNNER_PLATFORM='ios',RUNNER_ID='r',WORKSPACE=tmp_path,http_json=Mock(),ui_callback_payload=Mock())
    receipt = dict(verified=True,message_id='om_ab',version='2.0.5',code='79',package='com.kfb.3d',build='234')
    installer = Mock(return_value=receipt)
    monkeypatch.setattr(mobile_ios_overlay,'install',installer)
    smoke = lambda _: dict(status='passed')
    one = execute(job,runner,smoke)
    two = execute(job,runner,smoke)
    assert one==two and installer.call_count == 1
    same_batch = execute(dict(job,job_id='uib_1_1_2'),runner,smoke)
    assert same_batch == one and installer.call_count == 1
    with pytest.raises(ValueError):
        execute(dict(job,job_id='other'),runner,smoke)
    assert installer.call_count == 1


def test_unconfirmed_recovery_cannot_repeat_system_confirmation(tmp_path,monkeypatch):
    spec = dict(message_id='om_a',version='2.0.5',code='79',build='234',url='https://www.pgyer.com/example')
    base = dict(release_install=spec,ui_execution_contract='ui-v1',ui_claim_token='claim',ui_batch_id='uib_test',
                app_id='com.kfb.model',runtime_environment='qa',platform='ios',target_runner_id='r',
                device_id='d',target_package='com.kfb.3d')
    runner=SimpleNamespace(RUNNER_PLATFORM='ios',RUNNER_ID='r',WORKSPACE=tmp_path,http_json=Mock(),ui_callback_payload=Mock())
    installer=Mock(side_effect=RuntimeError('interrupted'))
    monkeypatch.setattr(mobile_ios_overlay,'install',installer)
    first='uib_test_1_1'
    with pytest.raises(RuntimeError):
        execute(dict(base,job_id=first),runner,Mock())
    state=tmp_path/first/'ios-overlay-state.json'
    state.parent.mkdir()
    state.write_text(json.dumps({'confirmation_attempt':123}))
    with pytest.raises(ValueError):
        execute(dict(base,job_id='uib_test_1_2'),runner,Mock())
    assert installer.call_count==1


def test_verified_download_blocker_can_retry_without_reusing_an_install(tmp_path, monkeypatch):
    spec = dict(message_id='om_android',version='2.0.6',code='60',build='528',url='https://www.pgyer.com/example')
    job = dict(release_install=spec,ui_execution_contract='ui-v1',ui_claim_token='claim',ui_batch_id='uib_1',
               app_id='com.kfb.model',runtime_environment='qa',platform='android',target_runner_id='r',
               device_id='d',target_package='com.kfb.model',job_id='uib_1_1_1')
    runner = SimpleNamespace(RUNNER_PLATFORM='android',RUNNER_ID='r',WORKSPACE=tmp_path,http_json=Mock(),ui_callback_payload=Mock())
    receipt = dict(verified=True,message_id=spec['message_id'],version=spec['version'],code='60',
                   package='com.kfb.model',build='528')
    installer = Mock(side_effect=[mobile_android_overlay.DistributionBuildChanged('分发页的 Build 与所选构建不一致'),receipt])
    monkeypatch.setattr(mobile_android_overlay,'install',installer)
    smoke = lambda _: dict(status='passed')
    with pytest.raises(mobile_android_overlay.DistributionBuildChanged):
        execute(job,runner,smoke)
    assert not list((tmp_path/'mobile-overlay-receipts').glob('*.intent'))
    result = execute(dict(job,job_id='uib_1_1_2'),runner,smoke)
    assert result['status']=='passed'
    assert 'uib_1_1_2' in result['stdout']
    assert installer.call_count==2


def test_explicit_defect_retest_gets_fresh_receipt_then_deduplicates(tmp_path, monkeypatch):
    spec = dict(message_id='om_fix', version='2.0.5', code='79', build='234', url='https://www.pgyer.com/example')
    job = dict(release_install=spec, ui_execution_contract='ui-v1', ui_claim_token='claim', ui_batch_id='uib_original',
               app_id='com.kfb.model', runtime_environment='qa', platform='ios', target_runner_id='r',
               device_id='d', target_package='com.kfb.3d', job_id='uib_original_1_1')
    runner = SimpleNamespace(RUNNER_PLATFORM='ios', RUNNER_ID='r', WORKSPACE=tmp_path,
                             http_json=Mock(), ui_callback_payload=Mock())
    installer = Mock(return_value=dict(verified=True, message_id='om_fix', version='2.0.5',
                                       code='79', package='com.kfb.3d', build='234'))
    monkeypatch.setattr(mobile_ios_overlay, 'install', installer)
    execute(job, runner, lambda _: dict(status='passed'))
    retest = dict(job, ui_batch_id='uib_retest', job_id='uib_retest_1_1',
                  release_install=dict(spec, defect_retest_key='defect-retest-' + 'f'*64))
    result = execute(retest, runner, lambda _: dict(status='passed'))
    assert 'uib_retest_1_1' in result['stdout']
    assert execute(retest, runner, lambda _: dict(status='passed')) == result
    assert installer.call_count == 2


@pytest.mark.parametrize('platform', ['ios', 'android'])
def test_old_android_module_does_not_mask_install_error_or_release_intent(tmp_path, monkeypatch, platform):
    spec = dict(message_id='om_a', version='2.0.6', code='80', build='250', url='https://pgyer.com/example')
    job = dict(release_install=spec, ui_execution_contract='ui-v1', ui_claim_token='claim', ui_batch_id='uib_test',
               app_id='com.kfb.model', runtime_environment='qa', platform=platform, target_runner_id='r',
               device_id='d', target_package='com.kfb.3d' if platform == 'ios' else 'com.kfb.model',
               job_id='uib_test_1_1')
    runner = SimpleNamespace(RUNNER_PLATFORM=platform, RUNNER_ID='r', WORKSPACE=tmp_path,
                             http_json=Mock(), ui_callback_payload=Mock())
    monkeypatch.delattr(mobile_android_overlay, 'DistributionBuildChanged')
    helper = mobile_ios_overlay if platform == 'ios' else mobile_android_overlay
    error = RuntimeError('安装页面不可见')
    monkeypatch.setattr(helper, 'install', Mock(side_effect=error))
    with pytest.raises(RuntimeError) as raised:
        execute(job, runner, lambda _: pytest.fail('unexpected smoke'))
    assert raised.value is error
    assert len(list((tmp_path / 'mobile-overlay-receipts').glob('*.intent'))) == 1
    assert not list((tmp_path / 'mobile-overlay-receipts').glob('*.json'))
