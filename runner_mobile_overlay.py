"""Perform a mobile release overlay once per received build notice and device."""
import hashlib
import json
import os
import re
from pathlib import Path
import threading
import time


def execute(job, runner, run):
    spec = job['release_install']
    if (job.get('ui_execution_contract') != 'ui-v1' or not job.get('ui_claim_token')
            or not job.get('ui_batch_id') or job.get('app_id') != 'com.kfb.model'
            or job.get('runtime_environment') != 'qa' or job.get('platform') != runner.RUNNER_PLATFORM
            or job.get('target_runner_id') != runner.RUNNER_ID):
        raise ValueError('覆盖安装需要已领取的 QA 发包验收批次')
    identity = spec['message_id'] + '/' + job['device_id']
    if operation := spec.get('defect_retest_key'):
        if not isinstance(operation, str) or not re.fullmatch(r'defect-retest-[0-9a-f]{64}', operation):
            raise ValueError('缺陷复测覆盖安装标识无效')
        identity += '/' + operation
    key = hashlib.sha256(identity.encode()).hexdigest()
    ledger = Path(runner.WORKSPACE) / 'mobile-overlay-receipts'
    ledger.mkdir(exist_ok=True, mode=0o700, parents=True)
    intent, result = ledger/(key+'.intent'), ledger/(key+'.json')
    if result.exists():
        data = json.loads(result.read_text())
        original = data['job_id']
        current = job['job_id']
        # A bounded page-load retry may reuse only the verified install from this
        # same frozen batch, case and device. Never take another batch's receipt.
        same_attempt_series = (original.startswith(job['ui_batch_id'] + '_')
                               and current.rsplit('_',1)[0] == original.rsplit('_',1)[0]
                               and current.rsplit('_',1)[-1] in ('2','3','4'))
        if (current != original and not same_attempt_series) or data['notice'] != spec:
            raise ValueError('同一通知已有安装回执，请回查原批次')
        receipt = data['receipt']
    else:
        if runner.RUNNER_PLATFORM == 'ios':
            from scripts import mobile_ios_overlay as helper
            changed_build = ()
        else:
            from scripts import mobile_android_overlay as helper
            # Older adapters have no typed pre-install exception. Keep the intent on any other error.
            changed_build = getattr(helper, 'DistributionBuildChanged', ())
        try:
            with intent.open('x') as stream:
                json.dump({'job_id':job['job_id'],'notice':spec},stream)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            prior = json.loads(intent.read_text())
            old_job = prior.get('job_id', '')
            before_confirmation = (Path(runner.WORKSPACE) / old_job / 'ios-overlay-state.json')
            if (runner.RUNNER_PLATFORM != 'ios' or not old_job.endswith('_1')
                    or old_job.rsplit('_',1)[0] + '_2' != job['job_id']
                    or not old_job.startswith(job['ui_batch_id'] + '_')
                    or spec != prior.get('notice') or before_confirmation.exists()):
                raise ValueError('同一通知已有安装操作，须核对原批次回执') from None
            # Only a second attempt of this same frozen batch can resume. The iOS
            # adapter persists its confirmation checkpoint before tapping Install.
            with intent.with_suffix('.recovery').open('x') as marker:
                marker.write(job['job_id'])
                marker.flush()
                os.fsync(marker.fileno())
        done=threading.Event()
        def progress():
            while not done.is_set():
                try:
                    runner.http_json('POST',f"/api/runner/jobs/{job['job_id']}/progress",
                        runner.ui_callback_payload(job['job_id'],dict(device_id=job['device_id'],progress=1,
                            current_task_name='覆盖安装',message='正在安装本条打包通知对应的手机版，并回读设备版本')),timeout=4)
                except (ValueError,OSError):
                    pass
                done.wait(10)
        started=time.time()
        monitor=threading.Thread(target=progress,daemon=True)
        monitor.start()
        try:
            receipt = helper.install(job,runner)
        except changed_build:
            # This exception is raised only during download, before adb install.
            intent.unlink()
            raise
        finally:
            done.set()
            monitor.join()
        if not (receipt.get('verified') and receipt.get('message_id')==spec['message_id']
                and receipt.get('version')==spec['version'] and str(receipt.get('code'))==spec['code']
                and receipt.get('package')==job['target_package'] and receipt.get('build')==spec['build']):
            raise ValueError('覆盖安装返回的真机凭据与通知不一致')
        receipt=dict(receipt,started_at=started,finished_at=time.time(),job_id=job['job_id'])
        tmp=result.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(job_id=job['job_id'],notice=spec,receipt=receipt)))
        os.replace(tmp,result)
    try:
        payload=run(job)
    except Exception as exc:
        payload=dict(status='failed',stderr='覆盖安装后运行失败：'+type(exc).__name__,attempts=[],duration=0,device_id=job['device_id'])
    payload['stdout']='WORKBENCH_OVERLAY '+json.dumps(receipt,ensure_ascii=False)+'\n'+(payload.get('stdout') or '')
    return payload
