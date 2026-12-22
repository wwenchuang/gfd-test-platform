from pathlib import Path

from runner_page_loading import assessment, render, run_pages


def test_threshold_uses_both_bounds_and_requires_frame_evidence():
    row = {'status':'observed','animation':'not_seen','duration_range_ms':[480,540]}
    assert assessment(row) == '阈值待定'
    row['duration_range_ms'] = [510,540]
    assert assessment(row) == '慢加载未见动画'
    row['animation'] = 'unknown'
    assert assessment(row) == '动画证据不足'
    row['animation'] = 'seen'
    assert assessment(row) == '慢加载已见动画'
    row['duration_range_ms'] = [440,500]
    assert assessment(row) == '本次未超过阈值'
    row['status'] = 'blocked'
    assert assessment(row) == '未取得耗时'


def test_page_failure_preserves_siblings_and_report_escapes_text(tmp_path):
    def collect(device, page, directory):
        if page == '成长':
            raise RuntimeError('offline')
        return {'page':page,'status':'observed','duration_range_ms':[650,680],
                'animation':'seen','detail':'<button>','evidence':[]}
    records = run_pages(['成长','首页'], 'device', tmp_path, collect, lambda *_: True)
    assert records[1]['page']=='首页' and records[0]['status']=='blocked'
    report = render('设备','Android','2.0.6 (60)',records,tmp_path)
    assert '&lt;button&gt;' in report and '650' in report
    assert '慢加载已见动画' in report and '未取得耗时' in report


def test_animation_onset_exposes_early_threshold_and_uncertainty(tmp_path):
    from runner_page_loading import onset_note
    row = {'page':'打印记录','status':'observed','animation':'seen','directory':'page-09',
           'duration_range_ms':[1000,1100],'animation_first_range_ms':[100,160]}
    assert '提前出现' in onset_note(row)
    assert assessment(row) == '阈值前已见动画'
    assert '100–160 ms' in render('OPPO','Android','2.0.6',[row],tmp_path)
    row['animation_first_range_ms']=[460,562]
    assert '跨过阈值' in onset_note(row)
    row['animation_first_range_ms']=[520,580]
    assert '超过阈值后' in onset_note(row)


def test_claimed_run_links_real_collector_results_and_stops_on_cancel(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import runner_page_loading as probe
    monkeypatch.setattr(probe, 'installed_version', lambda *_: ('2.0.5', '79'))
    job = dict(job_id='uib_trial_1_1',device_id='ios-device',target_runner_id='ios-runner',
               ui_execution_contract='ui-v1',ui_claim_token='sample',runtime_environment='qa',
               page_loading_probe=dict(requirement_id='7169491764',pages=list(probe.PAGES),
                                       threshold_ms=500,version_name='2.0.5',version_code='79',
                                       comparison_only=True,package='com.kfb.3d'))
    calls = []
    def update(job_id, payload):
        calls.append(payload['current_task_name'])
        return {} if len(calls) == 1 else {'ignored': 'terminal_job'}
    def upload(job_id, report, filename):
        assert '旧版对照' in report.read_text() and '首页' in report.read_text()
        return '/private/result', ''
    runner = SimpleNamespace(WORKSPACE=tmp_path, RUNNER_ID='ios-runner', RUNNER_PLATFORM='ios',
                             post_job_progress=update, upload_report_before_result=upload)
    result = probe.execute(job, runner, lambda device,page,out: dict(page=page, status='observed',
                           duration_range_ms=[310,400], animation='not_seen'))
    assert result['status'] == 'cancelled' and result['report_url'] == '/private/result'
    assert calls == ['首页','成长']
    assert sorted(p.name for p in (tmp_path/job['job_id']/'loading').glob('page-*')) == ['page-01']
